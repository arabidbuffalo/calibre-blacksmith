#!/usr/bin/env python3
"""Flag upstream Calibre-Web commits that are worth pulling in before the next release.

Usage: blacksmith_upstream.py <revision range>   (e.g. HEAD..upstream/master)

Prints a Markdown list of commits that look like security fixes or calibre
compatibility changes, or nothing if there are none.
Used by .github/workflows/blacksmith-sync-upstream.yml.
"""

import re
import subprocess
import sys

UPSTREAM = "https://github.com/janeczku/calibre-web/commit/"

SECURITY = re.compile(
    r"secur|vulnerab|\bcve-|\bxss\b|\bsqli\b|cross.site|csrf|inject|traversal|\bssrf\b|\brce\b|exploit|"
    r"saniti[sz]|auth(entication|orization)? bypass|privilege|unauthori[sz]ed|open redirect|"
    r"session fixation|denial of service|\bdos\b|escap(e|ing) (html|input|user)", re.I)
CALIBRE = re.compile(
    r"calibre ?\d|calibre version|new calibre|calibre[- ]db|metadata\.db|schema|custom col(umn)?s?\b", re.I)


def git(*args):
    return subprocess.run(("git",) + args, check=True, capture_output=True, text=True).stdout


def commits(rev_range):
    out = git("log", "--no-merges", "--format=%H%x1f%ad%x1f%s%x1f%b%x1e", "--date=short", rev_range)
    for entry in out.split("\x1e"):
        entry = entry.strip()
        if not entry:
            continue
        sha, date, subject, body = (entry.split("\x1f") + ["", "", "", ""])[:4]
        files = [f for f in git("show", "--format=", "--name-only", sha).splitlines() if f]
        yield sha, date, subject.strip(), body.strip(), files


def classify(subject, body, files):
    text = subject + "\n" + body
    reasons = []
    if SECURITY.search(text):
        reasons.append("security")
    if CALIBRE.search(text):
        reasons.append("calibre compatibility")
    return reasons


def main():
    rev_range = sys.argv[1] if len(sys.argv) > 1 else "HEAD..upstream/master"
    lines = []
    for sha, date, subject, body, files in commits(rev_range):
        reasons = classify(subject, body, files)
        if reasons:
            lines.append("- [ ] `%s` %s **%s** · %s · [view](%s%s)" % (
                sha[:10], date, subject.replace("|", "\\|"), ", ".join(reasons), UPSTREAM, sha))
    if lines:
        print("\n".join(lines))


if __name__ == "__main__":
    main()
