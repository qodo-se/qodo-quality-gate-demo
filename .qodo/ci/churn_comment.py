#!/usr/bin/env python3
"""churn_comment.py — put the churn advisory inside Qodo's findings comment.

Reviewers read one comment on a PR: the findings comment. A second bot comment
next to it is a second thing to notice, and it gets skipped. So this appends the
advisory to Qodo's own review comment, replacing its previous section rather
than stacking one per push.

There is no product-supported way to feed an external signal into the Qodo
review, so this edits the posted comment through the GitHub API. Two
consequences worth knowing:

  * Qodo owns that comment and rewrites it when it re-reviews. This script waits
    for the review to land, appends, then re-checks and re-appends if the
    section was overwritten in the meantime.
  * If the review never arrives, or the token cannot edit another app's comment,
    it falls back to a standalone comment so the advisory is never simply lost.

  churn_comment.py --repo o/r --pr 10 --body-file churn-comment.md
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time

MARKER = "<!-- churn-advisory -->"
END_MARKER = "<!-- /churn-advisory -->"
REVIEW_SIGNATURE = "Code Review by Qodo"


def gh_json(*args: str):
    out = subprocess.run(["gh", "api", *args], capture_output=True, text=True)
    if out.returncode != 0:
        return None
    try:
        return json.loads(out.stdout)
    except json.JSONDecodeError:
        return None


def find_review_comment(repo: str, pr: str):
    """The most recent Qodo findings comment, or None."""
    data = gh_json("repos/" + repo + "/issues/" + pr + "/comments", "--paginate")
    if not data:
        return None
    hits = [c for c in data if REVIEW_SIGNATURE in (c.get("body") or "")]
    return hits[-1] if hits else None


def find_own_comment(repo: str, pr: str):
    data = gh_json("repos/" + repo + "/issues/" + pr + "/comments", "--paginate")
    for c in data or []:
        if (c.get("body") or "").startswith(MARKER):
            return c
    return None


def strip_section(body: str) -> str:
    """Remove a previously appended advisory, leaving the rest byte-for-byte."""
    start = body.find(MARKER)
    if start == -1:
        return body
    end = body.find(END_MARKER, start)
    if end == -1:
        return body[:start].rstrip() + "\n"
    return (body[:start] + body[end + len(END_MARKER):]).rstrip() + "\n"


def write_body(path: str, text: str) -> None:
    with open(path, "w") as fh:
        fh.write(text)


def patch_comment(repo: str, comment_id: int, text: str, tmp: str) -> bool:
    write_body(tmp, text)
    out = subprocess.run(
        ["gh", "api", "-X", "PATCH",
         "repos/" + repo + "/issues/comments/" + str(comment_id),
         "-F", "body=@" + tmp],
        capture_output=True, text=True)
    if out.returncode != 0:
        print("churn_comment: cannot edit comment", comment_id, "--",
              out.stderr.strip()[:300], file=sys.stderr)
        return False
    return True


def post_comment(repo: str, pr: str, text: str, tmp: str) -> bool:
    write_body(tmp, text)
    out = subprocess.run(
        ["gh", "api", "-X", "POST", "repos/" + repo + "/issues/" + pr + "/comments",
         "-F", "body=@" + tmp],
        capture_output=True, text=True)
    if out.returncode != 0:
        print("churn_comment: cannot post a comment --",
              out.stderr.strip()[:300], file=sys.stderr)
        return False
    return True


def apply_to_review(repo: str, pr: str, section: str, tmp: str) -> bool:
    review = find_review_comment(repo, pr)
    if not review:
        return False
    body = strip_section(review.get("body") or "")
    return patch_comment(repo, int(review["id"]), body + "\n\n" + section, tmp)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--pr", required=True)
    ap.add_argument("--body-file", required=True)
    ap.add_argument("--wait", type=int, default=300,
                    help="seconds to wait for the Qodo review to be posted")
    ap.add_argument("--watch", type=int, default=600,
                    help="seconds to keep re-applying after a Qodo rewrite")
    ap.add_argument("--stable", type=int, default=180,
                    help="stop once the section has survived this long")
    ap.add_argument("--interval", type=int, default=30,
                    help="seconds between checks while watching")
    ap.add_argument("--tmp", default="churn-comment-payload.md")
    a = ap.parse_args()

    with open(a.body_file) as fh:
        section = fh.read().strip()

    deadline = time.monotonic() + a.wait
    attached = False
    while True:
        attached = apply_to_review(a.repo, a.pr, section, a.tmp)
        if attached or time.monotonic() >= deadline:
            break
        print("churn_comment: no findings comment yet, waiting", flush=True)
        time.sleep(15)

    if not attached:
        # The review never showed up, or the token could not edit it. A visible
        # advisory in the wrong place beats a correct one nobody sees.
        own = find_own_comment(a.repo, a.pr)
        if own:
            ok = patch_comment(a.repo, int(own["id"]), section, a.tmp)
        else:
            ok = post_comment(a.repo, a.pr, section, a.tmp)
        print("churn_comment: fell back to a standalone comment, ok=" + str(ok))
        sys.exit(0 if ok else 1)

    print("churn_comment: appended to the findings comment", flush=True)

    # Qodo rewrites its comment every time it re-reviews, which drops the
    # section. A single re-check is not enough: on this repo the review was
    # rewritten again 70s after the first re-apply. Keep watching until the
    # section has survived --stable seconds, or --watch runs out.
    watch_until = time.monotonic() + a.watch
    survived_since = time.monotonic()
    while time.monotonic() < watch_until:
        time.sleep(a.interval)
        review = find_review_comment(a.repo, a.pr)
        if review is None:
            continue
        if MARKER in (review.get("body") or ""):
            if time.monotonic() - survived_since >= a.stable:
                print("churn_comment: section stable, done")
                return
            continue
        print("churn_comment: section was overwritten, re-applying", flush=True)
        apply_to_review(a.repo, a.pr, section, a.tmp)
        survived_since = time.monotonic()

    print("churn_comment: watch window ended; a later re-review can still drop "
          "the section until the next push re-applies it")


if __name__ == "__main__":
    main()
