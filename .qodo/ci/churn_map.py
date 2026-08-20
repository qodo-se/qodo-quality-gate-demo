#!/usr/bin/env python3
"""churn-map.py — find code regions that get REWRITTEN over and over.

Walks history oldest->newest, maintains a per-line "rewrite depth" counter in
current-file coordinates, splicing it with every diff hunk. A line's depth = how
many times that spot has been replaced (not how many times the file changed).

  depth 1 = written once, never touched again
  depth 4 = that region has been rewritten 3 times since it first appeared

Units:
  --unit commit  depth increments per commit          (default)
  --unit pr      depth increments per PR              (rewritten across N PRs)

--unit pr needs the branch commits behind each merge; if git cannot list them
the PR is skipped with a message on stderr rather than counted incompletely.

Usage:
  churn-map.py <repo> [--since 90.days] [--unit pr] [--min-depth 3]
               [--top 20] [--path 'src/**'] [--json out.json]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections import defaultdict
from fnmatch import fnmatch

HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
SENTINEL = "\x01C\x01"
SKIP_SUFFIX = (
    ".lock", ".sum", ".min.js", ".map", ".svg", ".png", ".jpg", ".jpeg", ".gif",
    ".pdf", ".ico", ".woff", ".woff2", ".ttf", ".zip", ".pbxproj",
)
SKIP_NAMES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "Cargo.lock",
              "poetry.lock", "go.sum", "Gemfile.lock", "composer.lock",
              "CHANGELOG.md", "VERSION", "version.txt",
              ".release-please-manifest.json"}


def git(repo: str, *args: str) -> str:
    out = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True)
    if out.returncode != 0:
        sys.exit(f"git {' '.join(args)} failed: {out.stderr.strip()}")
    return out.stdout


def skip(path: str) -> bool:
    base = os.path.basename(path)
    return base in SKIP_NAMES or path.endswith(SKIP_SUFFIX)


def matches(path: str, globs: list[str]) -> bool:
    if not globs:
        return True
    return any(fnmatch(path, g) or fnmatch(path, g.rstrip("/") + "/*") or
               path.startswith(g.rstrip("/") + "/") for g in globs)


def pr_map(repo: str, rev: str = "HEAD") -> dict[str, str]:
    """commit sha -> PR number, derived from merge commits. {} if none found."""
    mapping: dict[str, str] = {}
    log = git(repo, "log", "--merges", "--format=%H %P%x09%s", rev)
    for line in log.splitlines():
        if "\t" not in line:
            continue
        shas, subject = line.split("\t", 1)
        m = re.search(r"#(\d+)", subject)
        if not m:
            continue
        parts = shas.split()
        if len(parts) < 3:  # need the commit itself plus both parents
            continue
        merge, first, second = parts[0], parts[1], parts[2]
        pr = m.group(1)
        mapping[merge] = pr
        rng = subprocess.run(
            ["git", "-C", repo, "rev-list", "..".join((first, second))],
            capture_output=True, text=True)
        if rng.returncode != 0:
            # Swallowing this would drop every commit on that PR's branch, and
            # each dropped commit is then attributed to its own pseudo-unit --
            # which inflates depth. Report the gap instead of guessing.
            print("churn_map: cannot list commits for PR", pr, "--",
                  rng.stderr.strip() or "unknown git error", file=sys.stderr)
            continue
        for sha in rng.stdout.split():
            mapping.setdefault(sha, pr)
    return mapping


def walk(repo: str, since: str | None, paths: list[str], unit: str,
         max_hunk_lines: int, rev: str = "HEAD",
         ) -> tuple[dict[str, list], dict[str, dict]]:
    args = ["log", "--reverse", "--no-merges", "-M", "-U0", "-p", "--no-color",
            f"--format={SENTINEL}%H%x09%at%x09%an%x09%s", rev]
    if since:
        args += [f"--since={since}"]
    # NB: no git pathspec — `git log -p -- <path>` computes diffs against the
    # SIMPLIFIED parent, which inflates hunks. Filter in Python instead.

    prs = pr_map(repo, rev) if unit == "pr" else {}
    depth: dict[str, list[int]] = {}          # file -> per-line depth
    owners: dict[str, list[set]] = {}         # file -> per-line set of units
    meta: dict[str, dict] = defaultdict(lambda: {"commits": set(), "prs": set(),
                                                 "authors": set(), "last": 0})

    cur_file = None
    sha = author = subject = ""
    ts = 0
    offset = 0

    def ensure(f: str, n: int) -> None:
        depth.setdefault(f, [])
        owners.setdefault(f, [])
        while len(depth[f]) < n:
            depth[f].append(0)
            owners[f].append(set())

    for raw in git(repo, *args).splitlines():
        if raw.startswith(SENTINEL):
            sha, t, author, subject = (raw[len(SENTINEL):].split("\t", 3) + ["", "", ""])[:4]
            ts = int(t) if t.isdigit() else 0
            cur_file, offset = None, 0
            continue
        if raw.startswith("diff --git "):
            cur_file, offset = None, 0
            continue
        if raw.startswith("rename from "):
            old = raw[len("rename from "):]
            continue
        if raw.startswith("rename to "):
            new = raw[len("rename to "):]
            if old in depth:
                depth[new], owners[new] = depth.pop(old), owners.pop(old)
                if old in meta:
                    meta[new] = meta.pop(old)
            continue
        if raw.startswith("--- "):
            continue
        if raw.startswith("+++ "):
            p = raw[4:]
            cur_file = None if p == "/dev/null" else p[2:] if p.startswith("b/") else p
            if cur_file and (skip(cur_file) or not matches(cur_file, paths)):
                cur_file = None
            offset = 0
            continue
        if not raw.startswith("@@") or cur_file is None:
            continue

        m = HUNK.match(raw)
        if not m:
            continue
        old_start = int(m.group(1))
        old_len = 1 if m.group(2) is None else int(m.group(2))
        new_len = 1 if m.group(4) is None else int(m.group(4))
        if max(old_len, new_len) > max_hunk_lines:
            offset += new_len - old_len
            continue

        unit_id = prs.get(sha, f"c:{sha[:12]}") if unit == "pr" else sha[:12]
        idx = max(0, old_start - 1 + offset) if old_len else max(0, old_start + offset)
        ensure(cur_file, idx + old_len)

        removed_depth = depth[cur_file][idx:idx + old_len]
        removed_owners: set = set().union(*owners[cur_file][idx:idx + old_len]) \
            if old_len else set()
        base = max(removed_depth) if removed_depth else 0
        # rewriting the same region again inside one unit is not a new rewrite
        bump = 0 if (unit_id in removed_owners) else 1
        new_depth = base + bump if old_len else 1

        # Slice assignment rather than a per-line loop: one splice swaps the
        # removed span for the rewritten one. Each new line gets its own owner
        # set -- sharing a single set object would make a later update to one
        # line silently apply to all of them.
        depth[cur_file][idx:idx + old_len] = [new_depth] * new_len
        owners[cur_file][idx:idx + old_len] = [
            set(removed_owners) | {unit_id} for _ in range(new_len)]

        if old_len and new_len == 0 and idx < len(depth[cur_file]):
            # pure deletion: the survivors next door absorbed a rewrite
            depth[cur_file][idx] = max(depth[cur_file][idx], base + bump)
            owners[cur_file][idx] |= removed_owners | {unit_id}

        mm = meta[cur_file]
        mm["commits"].add(sha[:12])
        mm["authors"].add(author)
        mm["last"] = max(mm["last"], ts)
        if unit == "pr" and sha in prs:
            mm["prs"].add(prs[sha])
        mm["subject"] = subject

    return {f: list(zip(depth[f], owners[f])) for f in depth}, meta


def regions(rows: list, min_depth: int) -> list[tuple[int, int, int, set]]:
    """contiguous line runs at or above min_depth -> (start, end, depth, units)"""
    out, start, best, units = [], None, 0, set()
    for i, (d, o) in enumerate(rows, start=1):
        if d >= min_depth:
            if start is None:
                start, best, units = i, d, set(o)
            else:
                best, units = max(best, d), units | o
        elif start is not None:
            out.append((start, i - 1, best, units))
            start = None
    if start is not None:
        out.append((start, len(rows), best, units))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("repo")
    ap.add_argument("--since", default=None, help="e.g. 90.days, 2026-01-01")
    ap.add_argument("--unit", choices=["commit", "pr"], default="commit")
    ap.add_argument("--min-depth", type=int, default=3)
    ap.add_argument("--top", type=int, default=20)
    ap.add_argument("--path", action="append", default=[])
    ap.add_argument("--max-hunk-lines", type=int, default=1500)
    ap.add_argument("--json", dest="json_out", default=None)
    a = ap.parse_args()

    repo = os.path.abspath(os.path.expanduser(a.repo))
    files, meta = walk(repo, a.since, a.path, a.unit, a.max_hunk_lines)

    hot = []
    for f, rows in files.items():
        if not os.path.exists(os.path.join(repo, f)):
            continue  # deleted since
        for s, e, d, units in regions(rows, a.min_depth):
            hot.append({
                "file": f, "start": s, "end": e, "depth": d,
                "lines": e - s + 1,
                "units": sorted(u for u in units),
                "authors": sorted(meta[f]["authors"]),
                "last_touch": meta[f]["last"],
            })
    hot.sort(key=lambda r: (-r["depth"], -r["lines"]))

    label = "PRs" if a.unit == "pr" else "commits"
    print(f"# churn-map {repo}  unit={a.unit}  since={a.since or 'all'}  "
          f"min-depth={a.min_depth}")
    print(f"# {len(hot)} hot regions in {len({r['file'] for r in hot})} files\n")
    for r in hot[:a.top]:
        print(f"{r['depth']}x  {r['file']}:{r['start']}-{r['end']}  "
              f"({r['lines']} ln, {len(r['units'])} {label}, "
              f"{len(r['authors'])} author{'s' if len(r['authors']) > 1 else ''})")
    if len(hot) > a.top:
        print(f"\n… {len(hot) - a.top} more regions not shown (raise --top)")

    if a.json_out:
        with open(a.json_out, "w") as fh:
            json.dump(hot, fh, indent=2)
        print(f"\njson -> {a.json_out}")


if __name__ == "__main__":
    main()
