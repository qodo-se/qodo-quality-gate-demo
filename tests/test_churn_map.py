"""Tests for the rewrite-depth counter.

Each test builds a throwaway git repo so the expected depth is known exactly
rather than asserted against whatever this repo's history happens to look like.
"""
import os
import subprocess
import sys

import pytest

CI_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      ".qodo", "ci")
sys.path.append(CI_DIR)

churn_map = pytest.importorskip("churn_map")


def run(repo, *args):
    subprocess.run(["git", "-C", repo, *args], check=True,
                   capture_output=True, text=True)


def commit(repo, name, body, message):
    with open(os.path.join(repo, name), "w") as fh:
        fh.write(body)
    run(repo, "add", name)
    run(repo, "commit", "-m", message)


@pytest.fixture
def repo(tmp_path):
    d = str(tmp_path / "r")
    os.makedirs(d)
    run(d, "init", "-q", "-b", "main")
    run(d, "config", "user.email", "t@example.com")
    run(d, "config", "user.name", "Test")
    return d


def depths(repo, path):
    files, _ = churn_map.walk(repo, None, [], "commit", 1500)
    return [d for d, _ in files[path]]


def test_untouched_lines_stay_at_depth_one(repo):
    commit(repo, "a.txt", "one\ntwo\nthree\n", "add")
    assert depths(repo, "a.txt") == [1, 1, 1]


def test_depth_counts_rewrites_of_the_same_line(repo):
    commit(repo, "a.txt", "one\ntwo\nthree\n", "add")
    commit(repo, "a.txt", "one\nTWO\nthree\n", "rewrite 1")
    commit(repo, "a.txt", "one\nTwO\nthree\n", "rewrite 2")
    # only the middle line was replaced, twice, on top of its original write
    assert depths(repo, "a.txt") == [1, 3, 1]


def test_editing_a_neighbour_does_not_inherit_depth(repo):
    commit(repo, "a.txt", "one\ntwo\nthree\n", "add")
    commit(repo, "a.txt", "one\nTWO\nthree\n", "rewrite the middle")
    commit(repo, "a.txt", "one\nTWO\nTHREE\n", "touch the last line once")
    d = depths(repo, "a.txt")
    assert d[1] == 2, "the twice-written line"
    assert d[2] == 2, "the once-rewritten neighbour must not inherit depth 3"


def test_pure_insertion_is_not_a_rewrite(repo):
    commit(repo, "a.txt", "one\ntwo\n", "add")
    commit(repo, "a.txt", "one\ninserted\ntwo\n", "insert a line")
    assert depths(repo, "a.txt") == [1, 1, 1]


def test_rename_carries_history(repo):
    commit(repo, "a.txt", "one\ntwo\nthree\n", "add")
    commit(repo, "a.txt", "one\nTWO\nthree\n", "rewrite")
    run(repo, "mv", "a.txt", "b.txt")
    run(repo, "commit", "-m", "rename")
    assert depths(repo, "b.txt") == [1, 2, 1]


def test_regions_merges_contiguous_hot_lines(repo):
    rows = [(1, set()), (3, {"x"}), (4, {"y"}), (1, set()), (3, {"z"})]
    assert [(s, e, d) for s, e, d, _ in churn_map.regions(rows, 3)] == [
        (2, 3, 4), (5, 5, 3)]


def test_lockfiles_are_skipped(repo):
    assert churn_map.skip("package-lock.json")
    assert churn_map.skip("vendor/yarn.lock")
    assert not churn_map.skip("app/main.py")
