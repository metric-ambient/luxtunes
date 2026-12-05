"""Checks what is about to be committed or pushed, and stops anything that
does not belong in the public repository.

    python3 packaging/check_push.py staged      what `git commit` would commit now
    python3 packaging/check_push.py outgoing    the commits not on GitHub yet
    python3 packaging/check_push.py pre-push    (run by git itself: .githooks/pre-push)

The pre-push hook runs it on every `git push` once git is told where the hook
is (once, on each computer):

    git config core.hooksPath .githooks

It stops (exit code 1, nothing pushed) when a file:
  * is outside the project's own files (ALLOWED), such as a working folder
    or notes kept beside the project;
  * looks like personal data or media (BLOCKED: databases, music, videos,
    library exports, apps and archives);
  * is another git repository inside this one;
  * is bigger than MAX_FILE, or all of them together bigger than MAX_TOTAL;
and when a commit's author or committer e-mail is not a GitHub noreply
address. A file that does belong somewhere new is allowed by adding its
place to ALLOWED here, on purpose.

Standard-library Python only, so it runs without the project's environment.
"""

from __future__ import annotations

import fnmatch
import os
import subprocess
import sys

# The project's own files: the top-level folders, and the single files at the top.
ALLOWED_FOLDERS = ("src/", "tests/", "docs/", "packaging/", ".github/", ".githooks/")
ALLOWED_FILES = ("README.md", "LICENSE", "pyproject.toml", ".gitignore")

# Never published, wherever they are (the test fixtures excepted).
BLOCKED = ("*.db", "*.db-*", "*.sqlite", "*.itl", "*iTunes*Library*.xml",
           "*.mp3", "*.m4a", "*.m4b", "*.m4p", "*.flac", "*.wav", "*.aif", "*.aiff",
           "*.aac", "*.ogg", "*.opus", "*.wma", "*.mp4", "*.m4v", "*.mov", "*.mkv",
           "*.avi", "*.apk", "*.aab", "*.AppImage", "*.exe", "*.dmg", "*.zip", "*.7z",
           "*.tar", "*.tar.*", "*.whl", "*.ipsw", "*.odt", "*.docx", "*.pdf", "*.pem",
           "*.key", "*.p12", "*.env", "*.so", "*.dylib", "*.dll")
FIXTURES = "tests/fixtures/"

MAX_FILE = 2 * 1024 * 1024           # the largest project file is well under 1 MB
MAX_TOTAL = 10 * 1024 * 1024         # for everything checked at once
NOREPLY = "users.noreply.github.com"
NO_OBJECT = "0" * 40
GITLINK = "160000"                   # (a repository inside this one)


def git(*args: str, data: bytes | None = None) -> bytes:
    done = subprocess.run(["git", *args], input=data, capture_output=True)
    if done.returncode != 0:
        raise SystemExit(f"STOPPED: git {' '.join(args)} failed: "
                         f"{done.stderr.decode('utf-8', 'replace').strip()}")
    return done.stdout


# ---- What is being checked -------------------------------------------------------------------

def parse_raw(output: bytes) -> list[tuple[str, str, str]]:
    """(mode, object id, path) for each file added or changed, from
    `git diff --raw -z` style output (deleted files are left out)."""
    found = []
    fields = output.split(b"\0")
    i = 0
    while i < len(fields) - 1:
        head = fields[i].decode("utf-8", "replace")
        if not head.startswith(":"):
            i += 1
            continue
        _, new_mode, _, new_id, status = head[1:].split(" ")[:5]
        paths = 2 if status[:1] in ("R", "C") else 1
        path = fields[i + paths].decode("utf-8", "replace")
        if not status.startswith("D"):
            found.append((new_mode, new_id, path))
        i += 1 + paths
    return found


def staged() -> list[tuple[str, str, str]]:
    """The files `git commit` would commit now."""
    has_head = subprocess.run(["git", "rev-parse", "-q", "--verify", "HEAD"],
                              capture_output=True).returncode == 0
    base = "HEAD" if has_head else git("hash-object", "-t", "tree", "/dev/null").decode().strip()
    return parse_raw(git("diff", "--cached", "--raw", "-z", "--no-renames", "--no-abbrev", base))


def unpublished_commits(tips: list[str]) -> list[str]:
    """The commits leading to these that no remote branch or tag has yet."""
    if not tips:
        return []
    out = git("rev-list", *tips, "--not", "--remotes")
    return out.decode().split()


def commit_files(commits: list[str]) -> list[tuple[str, str, str]]:
    found = {}
    for commit in commits:
        out = git("diff-tree", "-r", "--root", "--no-commit-id", "--raw", "-z", "--no-renames",
                  "--no-abbrev", commit)
        for mode, object_id, path in parse_raw(out):
            found[(path, object_id)] = (mode, object_id, path)
    return list(found.values())


def commit_emails(commits: list[str]) -> list[tuple[str, str]]:
    """(commit, e-mail) for each author and committer e-mail."""
    found = []
    for commit in commits:
        out = git("show", "-s", "--format=%ae%n%ce", commit).decode().split()
        found += [(commit[:10], email) for email in out]
    return found


def sizes(object_ids: list[str]) -> dict[str, int]:
    ids = [i for i in object_ids if i != NO_OBJECT]
    if not ids:
        return {}
    out = git("cat-file", "--batch-check=%(objectname) %(objectsize)",
              data=("\n".join(ids) + "\n").encode()).decode().splitlines()
    found = {}
    for line in out:
        parts = line.split()
        if len(parts) == 2 and parts[1].isdigit():
            found[parts[0]] = int(parts[1])
    return found


# ---- The rules --------------------------------------------------------------------------------

def problems(files: list[tuple[str, str, str]], file_sizes: dict[str, int],
             emails: list[tuple[str, str]] = ()) -> list[str]:
    found = []
    total = 0
    for mode, object_id, path in sorted(files, key=lambda f: f[2]):
        name = path.rsplit("/", 1)[-1]
        if mode == GITLINK:
            found.append(f"{path}: another git repository inside this one")
            continue
        if not (path.startswith(ALLOWED_FOLDERS) or path in ALLOWED_FILES):
            found.append(f"{path}: not one of the project's own files (see ALLOWED in "
                         "packaging/check_push.py)")
        elif not path.startswith(FIXTURES) and any(
                fnmatch.fnmatch(name, pattern) for pattern in BLOCKED):
            found.append(f"{path}: looks like personal data, media, or a built file")
        size = file_sizes.get(object_id, 0)
        total += size
        if size > MAX_FILE:
            found.append(f"{path}: {size / 1024 / 1024:.1f} MB, larger than any project file")
    if total > MAX_TOTAL:
        found.append(f"all of it together is {total / 1024 / 1024:.1f} MB, far more than a "
                     "normal change")
    for commit, email in emails:
        if not email.endswith(NOREPLY):
            found.append(f"commit {commit} has an e-mail that is not a GitHub noreply address")
    return found


def report(what: str, files, file_sizes, emails=()) -> int:
    total = sum(file_sizes.get(object_id, 0) for _, object_id, _ in files)
    print(f"{what}: {len(files)} file(s), {total / 1024:.0f} KB")
    found = problems(files, file_sizes, emails)
    if not found:
        return 0
    print("\nSTOPPED: nothing was committed or pushed, because:")
    for problem in found[:40]:
        print(f"  * {problem}")
    if len(found) > 40:
        print(f"  ... and {len(found) - 40} more")
    return 1


def main(argv: list[str]) -> int:
    command = argv[0] if argv else ""
    if subprocess.run(["git", "rev-parse", "--show-toplevel"],
                      capture_output=True).returncode != 0:
        # Run from outside a repository: check the one this script is in.
        os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if command == "staged":
        files = staged()
        email = subprocess.run(["git", "config", "user.email"], capture_output=True,
                               text=True).stdout.strip()
        return report("To be committed", files, sizes([f[1] for f in files]),
                      [("about to be made", email)])
    if command in ("outgoing", "pre-push"):
        if command == "pre-push":
            tips = []
            for line in sys.stdin.read().splitlines():
                parts = line.split()
                if len(parts) == 4 and parts[1] != NO_OBJECT:      # (not a deletion)
                    tips.append(parts[1])
        else:
            tips = ["HEAD"]
        commits = unpublished_commits(tips)
        files = commit_files(commits)
        return report(f"To be pushed ({len(commits)} commit(s))", files,
                      sizes([f[1] for f in files]), commit_emails(commits))
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
