#!/usr/bin/env python3
"""churn_gate.py — advisory PR check: does this diff land in code that has
already been rewritten several times?

Rationale: review capacity, not code generation, is the bottleneck. A 400-line
PR is not uniformly risky — the lines that have been rewritten three times
already are where the defects and the re-reviews cluster. This check tells the
reviewer where to spend their attention first.

It computes a per-line "rewrite depth" over history up to the merge base
(churn_map.py), then intersects the PR's diff with the regions at or above the
threshold. Advisory by default: it annotates and writes a job summary, and only
fails the build with --fail-at.

  churn_gate.py --base origin/main --head HEAD --min-depth 3
  churn_gate.py --base origin/main --head HEAD --min-depth 3 --fail-at 5
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

# Plain import, no sys.path surgery: Python already puts this script's own
# directory at sys.path[0]. Mutating the module search path at runtime is the
# dynamic-module-load pattern the quality gate rejects, and it flagged this file
# for it -- correctly.
import churn_map as cm

HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
# Delimiters so churn_comment.py can find and replace its own previous section
# instead of stacking one per push -- whether that section sits in a standalone
# comment or inside Qodo's findings comment.
MARKER = "<!-- churn-advisory -->"
END_MARKER = "<!-- /churn-advisory -->"


def diff_ranges(repo: str, base: str, head: str) -> dict[str, list[tuple]]:
    """file -> [(base_start, base_end, head_start)] for every hunk in the PR.

    Base-side coordinates are what the churn map is indexed by; the head-side
    start is carried along so annotations land on the right line in the PR.
    """
    out = subprocess.run(
        ["git", "-C", repo, "diff", "--unified=0", "--no-color", "-M",
         f"{base}...{head}"],
        capture_output=True, text=True)
    if out.returncode != 0:
        sys.exit(f"git diff failed: {out.stderr.strip()}")

    ranges: dict[str, list[tuple]] = {}
    cur = None
    for line in out.stdout.splitlines():
        if line.startswith("+++ "):
            p = line[4:]
            cur = None if p == "/dev/null" else p[2:] if p.startswith("b/") else p
            if cur and cm.skip(cur):
                cur = None
            continue
        if not line.startswith("@@") or cur is None:
            continue
        m = HUNK.match(line)
        if not m:
            continue
        b_start = int(m.group(1))
        b_len = 1 if m.group(2) is None else int(m.group(2))
        h_start = int(m.group(3))
        # pure insertion (b_len == 0) sits between two base lines; probe the seam
        b_end = b_start + b_len - 1 if b_len else b_start
        ranges.setdefault(cur, []).append((max(1, b_start), max(1, b_end), h_start))
    return ranges


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=".")
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--min-depth", type=int, default=3)
    ap.add_argument("--fail-at", type=int, default=0,
                    help="exit 1 if any touched region is at or above this depth")
    ap.add_argument("--since", default=None)
    ap.add_argument("--unit", choices=["commit", "pr"], default="commit")
    ap.add_argument("--json", dest="json_out", default=None)
    ap.add_argument("--markdown", dest="markdown_out", default=None,
                    help="write the report body for a sticky PR comment")
    a = ap.parse_args()

    repo = os.path.abspath(a.repo)
    # A missing base ref must be loud. Falling back to the literal --base string
    # would either crash later with an unhelpful error or, worse, silently
    # measure churn against an unintended revision and report a clean PR.
    mb = subprocess.run(["git", "-C", repo, "merge-base", a.base, a.head],
                        capture_output=True, text=True)
    if mb.returncode != 0 or not mb.stdout.strip():
        print("churn_gate: no common ancestor for base", a.base, "and head",
              a.head, "--", mb.stderr.strip() or "git returned nothing",
              file=sys.stderr)
        print("hint: in CI the base branch is usually just not fetched; "
              "actions/checkout needs fetch-depth: 0 and an explicit fetch of "
              "the base ref.", file=sys.stderr)
        sys.exit(2)
    base_sha = mb.stdout.strip()

    files, meta = cm.walk(repo, a.since, [], a.unit, 1500, rev=base_sha)
    touched = diff_ranges(repo, base_sha, a.head)

    hits = []
    for f, hunks in touched.items():
        rows = files.get(f)
        if not rows:
            continue  # new file: nothing has been rewritten yet
        for b_start, b_end, h_start in hunks:
            # Depth must be measured on the lines this hunk actually replaces --
            # NOT on the enclosing high-churn run. Taking the run's max lets one
            # deep line 20 rows away inflate a quiet edit into a hotspot.
            lo = max(0, b_start - 2)          # -2: probe the seam for insertions
            hi = min(len(rows), b_end + 1)
            window = rows[lo:hi]
            if not window:
                continue
            depth = max(d for d, _ in window)
            if depth < a.min_depth:
                continue
            units: set = set()
            for d, o in window:
                if d == depth:
                    units |= o
            hits.append({
                "file": f, "line": h_start, "depth": depth,
                "base_region": f"{lo + 1}-{hi}",
                "units": sorted(units),
                "authors": sorted(meta[f]["authors"]),
            })
    # keep the deepest hit per (file, line)
    dedup: dict[tuple, dict] = {}
    for h in hits:
        k = (h["file"], h["line"])
        if h["depth"] > dedup.get(k, {}).get("depth", -1):
            dedup[k] = h
    hits = sorted(dedup.values(), key=lambda h: -h["depth"])

    label = "PRs" if a.unit == "pr" else "commits"
    for h in hits:
        print(f"::warning file={h['file']},line={h['line']}::Churn hotspot — "
              f"this region has been rewritten {h['depth']}x "
              f"({len(h['units'])} {label}, {len(h['authors'])} author{'s' if len(h['authors']) > 1 else ''}). "
              f"Review here first.")

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    lines = ["## Churn advisory", ""]
    if hits:
        lines += [f"This PR edits **{len(hits)}** region(s) that have already been "
                  f"rewritten {a.min_depth}x or more.", "",
                  "| Depth | Location | Spread |", "|---|---|---|"]
        for h in hits[:20]:
            lines.append(f"| {h['depth']}x | `{h['file']}:{h['line']}` | "
                         f"{len(h['units'])} {label}, {len(h['authors'])} author{'s' if len(h['authors']) > 1 else ''} |")
        if len(hits) > 20:
            lines.append(f"\n… {len(hits) - 20} more.")
        lines += ["", "Rewrite depth is per-line: how many times *that spot* has "
                  "been replaced, not how often the file changed. Deep regions are "
                  "where re-reviews and regressions cluster — start the review there."]
    else:
        lines.append(f"No edited region has been rewritten {a.min_depth}x or more. "
                     "Review in file order.")
    body = "\n".join(lines)
    if summary:
        with open(summary, "a") as fh:
            fh.write(body + "\n")
    print("\n" + body)

    # Annotations live under the Checks tab and a green check reads as "found
    # nothing", so the reviewer never sees them. Write the body out for the
    # workflow to post as a sticky PR comment -- the Conversation tab is where
    # the reviewer actually is.
    if a.markdown_out:
        with open(a.markdown_out, "w") as fh:
            fh.write(MARKER + "\n" + body + "\n" + END_MARKER + "\n")

    if a.json_out:
        with open(a.json_out, "w") as fh:
            json.dump(hits, fh, indent=2)

    if a.fail_at and any(h["depth"] >= a.fail_at for h in hits):
        print(f"::error::PR edits a region rewritten {a.fail_at}x or more; "
              f"split it out or get a second reviewer.")
        sys.exit(1)


if __name__ == "__main__":
    main()
