"""The patcher's number, raised whenever what it makes of the game's app has changed since the last release.

    python3 .github/patcher_number.py [--since TAG]

A server builds its app again after an update when the app it has was made by a patcher of another number
(tools/opendmtq_tools/builder.py reason_to_build()). A release whose patcher changed under its old number would leave the
app of every updated server as it was, and what the release mends in the app would reach nobody. Compares the files below
with those of TAG (the latest release before HEAD when none is named); exits 1 and says so when one of them changed and
VERSION did not. The standard library and git, as the release's other checks.
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

# The repository: this file is in .github/.
ROOT = Path(__file__).resolve().parent.parent
# Where the number stands, and beside it the modules that write into the app.
NUMBERED = "tools/opendmtq_tools/patch_apk.py"
PATCHER = (NUMBERED, "tools/opendmtq_tools/unity_assets.py", "tools/opendmtq_tools/client_marks.py", "tools/opendmtq_tools/goal_edits.py",
           "tools/opendmtq_tools/axml.py")


def number(text):
    """VERSION in patch_apk.py's text, or "" when it has none."""
    m = re.search(r'^VERSION = "([^"]+)"', text, re.M)
    return m.group(1) if m else ""


def problem(before, now):
    """What is wrong between two trees' patcher files ({path: text}), or "": something changed under the same number."""
    changed = [path for path in PATCHER if before.get(path) != now.get(path)]
    if changed and number(before.get(NUMBERED, "")) == number(now.get(NUMBERED, "")):
        return f"{', '.join(changed)} changed and {NUMBERED} still says VERSION {number(now.get(NUMBERED, ''))}"
    return ""


def git(*args):
    """A git command's output, or None when it fails (no such tag, no such file in that tree)."""
    done = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, encoding="utf-8")
    return done.stdout if done.returncode == 0 else None


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--since", help="the release to compare with (default: the latest one before HEAD)")
    args = parser.parse_args()
    # HEAD carries the new release's own tag when it is made: the one before is its parent's latest.
    since = args.since or (git("describe", "--tags", "--abbrev=0", "--match", "v[0-9]*", "HEAD^") or "").strip()
    if not since:
        print("no release before this one to compare the patcher with")
        return 0
    wrong = problem({p: git("show", f"{since}:{p}") for p in PATCHER},
                    {p: (ROOT / p).read_text(encoding="utf-8") for p in PATCHER})
    if wrong:
        print(f"since {since} {wrong}: the servers that update would keep their old app")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
