"""packaging/check_push.py: what may be committed and pushed, tried on small
throwaway repositories (with a local stand-in for GitHub)."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / "packaging" / "check_push.py"
HOOK = ROOT / ".githooks" / "pre-push"
NOREPLY = "12345+someone@users.noreply.github.com"

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          check=check)


def check(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(CHECK), *args], cwd=repo, capture_output=True,
                          text=True)


@pytest.fixture
def repo(tmp_path):
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    work = tmp_path / "work"
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    git(work, "config", "user.name", "someone")
    git(work, "config", "user.email", NOREPLY)
    git(work, "remote", "add", "origin", str(origin))
    (work / "src").mkdir()
    (work / "src" / "app.py").write_text("print('hello')\n")
    (work / "README.md").write_text("A project\n")
    git(work, "add", "src", "README.md")
    git(work, "commit", "-q", "-m", "start")
    git(work, "push", "-q", "origin", "main")
    return work


def test_the_projects_own_files_pass(repo):
    (repo / "src" / "more.py").write_text("x = 1\n")
    (repo / "tests" / "fixtures").mkdir(parents=True)
    (repo / "tests" / "fixtures" / "song.mp3").write_bytes(b"ID3 tiny")      # (a fixture)
    git(repo, "add", "src", "tests")
    done = check(repo, "staged")
    assert done.returncode == 0, done.stdout
    git(repo, "commit", "-q", "-m", "more")
    done = check(repo, "outgoing")
    assert done.returncode == 0 and "1 commit(s)" in done.stdout


@pytest.mark.parametrize("path, why", [
    ("Claude outputs/notes.md", "not one of the project's own files"),
    ("scratchpad.odt", "not one of the project's own files"),
    ("src/library.db", "personal data"),
    ("docs/Some Song.mp3", "personal data"),
    ("packaging/LuxTunes.apk", "personal data"),
])
def test_files_that_do_not_belong_are_stopped(repo, path, why):
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"data")
    git(repo, "add", "-f", path)
    done = check(repo, "staged")
    assert done.returncode == 1
    assert path in done.stdout and why in done.stdout


def test_a_huge_file_is_stopped(repo):
    (repo / "src" / "big.py").write_bytes(b"#" * (3 * 1024 * 1024))
    git(repo, "add", "src")
    done = check(repo, "staged")
    assert done.returncode == 1 and "larger than any project file" in done.stdout


def test_a_repository_inside_is_stopped(repo):
    inner = repo / "src" / "Other"
    subprocess.run(["git", "init", "-q", str(inner)], check=True)
    git(inner, "config", "user.email", NOREPLY)
    git(inner, "config", "user.name", "someone")
    (inner / "a.txt").write_text("a")
    git(inner, "add", "a.txt")
    git(inner, "commit", "-q", "-m", "a")
    git(repo, "add", "src")
    done = check(repo, "staged")
    assert done.returncode == 1 and "another git repository" in done.stdout


def test_a_personal_email_is_stopped(repo):
    git(repo, "config", "user.email", "someone@example.com")
    (repo / "src" / "more.py").write_text("x = 1\n")
    git(repo, "add", "src")
    assert "not a GitHub noreply address" in check(repo, "staged").stdout
    git(repo, "commit", "-q", "-m", "more")
    done = check(repo, "outgoing")
    assert done.returncode == 1 and "not a GitHub noreply address" in done.stdout


def test_the_hook_stops_a_push(repo):
    hooks = repo / ".githooks"
    hooks.mkdir()
    shutil.copy(HOOK, hooks / "pre-push")
    os.chmod(hooks / "pre-push", 0o755)
    (repo / "packaging").mkdir()
    shutil.copy(CHECK, repo / "packaging" / "check_push.py")
    git(repo, "config", "core.hooksPath", ".githooks")
    git(repo, "add", ".githooks", "packaging")
    git(repo, "commit", "-q", "-m", "the check")
    if not os.access(hooks / "pre-push", os.X_OK) or sys.platform == "win32":
        pytest.skip("hooks run only where the shell script can run")
    assert git(repo, "push", "-q", "origin", "main", check=False).returncode == 0
    (repo / "Claude outputs").mkdir()
    (repo / "Claude outputs" / "big.apk").write_bytes(b"x" * 100)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "oops")
    pushed = git(repo, "push", "origin", "main", check=False)
    assert pushed.returncode != 0
    assert "STOPPED" in pushed.stdout + pushed.stderr
    assert git(repo, "ls-remote", "origin", "main").stdout.split()[0] != \
        git(repo, "rev-parse", "HEAD").stdout.strip()


def test_the_hook_is_executable():
    assert os.stat(HOOK).st_mode & stat.S_IXUSR or sys.platform == "win32"


def test_gitignore_keeps_out_everything_beside_the_project(tmp_path):
    work = tmp_path / "work"
    subprocess.run(["git", "init", "-q", str(work)], check=True)
    shutil.copy(ROOT / ".gitignore", work / ".gitignore")

    def ignored(path):
        return git(work, "check-ignore", "-q", "--no-index", path, check=False).returncode == 0
    for path in ("Claude outputs/a.apk", "notes.odt", "Some Folder/x.py", ".ipodtest/lib.so",
                 "venv/bin/python", "src/luxtunes/x.pyc", "library.db"):
        assert ignored(path), path
    for path in ("src/luxtunes/x.py", "tests/test_x.py", "docs/a.md", "packaging/macos/build.py",
                 ".github/workflows/release.yml", ".githooks/pre-push", "README.md",
                 "LICENSE", "pyproject.toml", "tests/fixtures/small_library.xml"):
        assert not ignored(path), path


def test_run_from_outside_it_checks_its_own_repository(repo, tmp_path):
    (repo / "packaging").mkdir()
    shutil.copy(CHECK, repo / "packaging" / "check_push.py")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    done = subprocess.run([sys.executable, str(repo / "packaging" / "check_push.py"), "outgoing"],
                          cwd=elsewhere, capture_output=True, text=True)
    assert done.returncode == 0 and "0 commit(s)" in done.stdout
