"""Fail when the repository, new commit messages or a pull request text contain private details.

    python tools/check_public.py                 # scan tracked files
    python tools/check_public.py origin/main HEAD   # also scan commit messages; use it before a push

In a pull request workflow it also scans the title and description, read from the file that
GITHUB_EVENT_PATH names. A finding there is already visible: edit the text at once, delete the
old revision from the "edited" menu, and replace a secret that was in it.

Looks for links to AI coding sessions, private and Tailscale IP addresses,
Tailscale host names, 1Password references and personal home folders.
The repository is public: keep machine names, portals, accounts and paths
out of code, docs, screenshots, commit messages and pull requests.
Standard library only.
"""
import json
import os
import re
import subprocess
import sys

PATTERNS = {
    "AI session link": r"(?i)claude\.(ai|com)/(code|chat|project|share|artifact|public)",
    "AI session trailer": r"(?im)^\s*Claude-Session:",
    "Tailscale IP": r"\b100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}\b",
    "private IP": r"\b(10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b",
    "Tailscale host": r"\.ts\.net\b",
    "1Password reference": r"\bop://",
    "home folder": r"(?i)(C:\\Users\\(?!Public\b)\w|/Users/\w|/home/(?!runner\b)\w)",
}
# Only in pull request texts, where project tools add it
ATTRIBUTION = re.compile(r"(?im)^[\W_]*Requested by \*\*")
SKIP_EXT = (".pbf", ".png", ".jpg", ".gif", ".zip")
SELF = "tools/check_public.py"


def scan(text):
    return [(name, m.group(0)) for name, rx in PATTERNS.items() for m in re.finditer(rx, text)]


def scan_pull_request(event):
    """Findings in the title and description. The plain product link of the footer is allowed.

    Dependabot quotes release notes of others in the description, so only its title is read.
    """
    pr = event.get("pull_request") or {}
    bot = (pr.get("user") or {}).get("login") == "dependabot[bot]"
    problems = []
    for part in ("title",) if bot else ("title", "body"):
        text = (pr.get(part) or "").replace("](https://claude.ai/code)", "]")
        problems += ["pull request %s: %s" % (part, name) for name, _ in scan(text)]
        if ATTRIBUTION.search(text):
            problems.append("pull request %s: attribution line" % part)
    return problems


def git(*args):
    return subprocess.run(("git",) + args, check=True, capture_output=True, text=True,
                          encoding="utf-8", errors="replace").stdout


def main(argv):
    problems = []
    if os.environ.get("GITHUB_EVENT_PATH"):
        with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as f:
            event = json.load(f)
        problems += scan_pull_request(event)
        if (event.get("pull_request") or {}).get("state") == "closed":
            argv = []  # an edit after the merge: the commits may be gone and were checked before
    for path in git("ls-files", "-z").split("\0"):
        if not path or path == SELF or path.lower().endswith(SKIP_EXT):
            continue
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        except (UnicodeDecodeError, FileNotFoundError):
            continue
        for i, line in enumerate(text.splitlines(), 1):
            problems += ["%s:%d: %s: %s" % (path, i, n, v) for n, v in scan(line)]
    if len(argv) == 2:
        for sha in git("rev-list", "%s..%s" % tuple(argv)).split():
            problems += ["commit %s: %s: %s" % (sha[:9], n, v) for n, v in scan(git("log", "-1", "--format=%B", sha))]
    for p in problems:
        print(p)
    if problems:
        print("\nRemove these private details (see CONTRIBUTING.md, Privacy).")
        return 1
    print("No private details found.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
