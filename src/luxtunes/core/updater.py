"""Help → Check for Updates…: new versions of LuxTunes from GitHub releases.

Each release (built by .github/workflows/release.yml when a version tag is
pushed) carries these downloads:

  * LuxTunes-x86_64.AppImage, the ready-to-run app. A running AppImage
    updates by downloading the new one next to itself and swapping it in.
  * LuxTunes-Setup.exe, the Windows installer, which replaces LuxTunes.
  * LuxTunes-macOS-arm64.zip and LuxTunes-macOS-x86_64.zip, the Mac app
    (Apple silicon, Intel). A running Mac app downloads the one for its
    processor and swaps the new LuxTunes.app in for itself.
  * a .whl package, for copies installed with packaging/install.sh, which
    update by pip-installing it into their own environment.

A copy running from a source checkout is updated with `git pull` instead.

Nothing here goes online unless the caller passes approved=True, which the
window only does after the user says yes. Every download is checked against
the SHA-256 digest GitHub publishes for it before anything is installed, and
only comes from GitHub (see net.py). No Qt in here.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from luxtunes import __version__
from luxtunes.core import net
from luxtunes.core.net import NotApproved
from luxtunes.core.paths import data_home

REPO = "metric-ambient/luxtunes"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases"
APPIMAGE_NAME = "LuxTunes-x86_64.AppImage"
DOWNLOAD_PAGE = f"{RELEASES_PAGE}/latest/download/{APPIMAGE_NAME}"
MAX_DOWNLOAD = 1024 * 1024 * 1024      # no LuxTunes download is anywhere near 1 GB


class UpdateError(Exception):
    """Checking or installing didn't work; the message says why, in plain words."""


# ---- Which copy is running ---------------------------------------------------------

def app_dir() -> Path:
    """Where install.sh puts its copy (its own Python environment)."""
    return data_home() / "luxtunes" / "app"


def running_appimage() -> Path | None:
    """The AppImage file this copy runs from, or None."""
    path = os.environ.get("APPIMAGE")
    if path and getattr(sys, "frozen", False) and Path(path).is_file():
        return Path(path)
    return None


def installed_copy() -> bool:
    """True for the copy install.sh made."""
    try:
        return Path(sys.prefix).resolve() == app_dir().resolve()
    except OSError:
        return False


def running_mac_app() -> Path | None:
    """The LuxTunes.app this copy runs from (a Mac), or None."""
    if sys.platform != "darwin" or not getattr(sys, "frozen", False):
        return None
    app = Path(sys.executable).resolve().parents[2]          # LuxTunes.app/Contents/MacOS/…
    return app if app.suffix == ".app" else None


def mac_asset_name() -> str:
    """The Mac download for this computer's processor."""
    machine = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x86_64"
    return f"LuxTunes-macOS-{machine}.zip"


WINDOWS_SETUP_SUFFIX = "-Setup.exe"
_downloaded_setup: Path | None = None        # Windows: the installer, once downloaded


def kind() -> str:
    """"appimage", "windows", "mac", "installed" or "source": how this copy updates."""
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        return "windows"
    if running_mac_app():
        return "mac"
    if running_appimage():
        return "appimage"
    if installed_copy():
        return "installed"
    return "source"


def launcher() -> list[str]:
    """The command that starts this copy again (to restart after an update)."""
    if kind() == "windows" and _downloaded_setup is not None:
        # The installer replaces LuxTunes (closed meanwhile) and starts it again.
        return [str(_downloaded_setup), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]
    appimage = running_appimage()
    if appimage:
        return [str(appimage)]
    app = running_mac_app()
    if app:
        return ["/usr/bin/open", "-n", str(app)]
    script = Path(sys.prefix) / "bin" / "luxtunes"
    if script.exists():
        return [str(script)]
    return [sys.executable, "-m", "luxtunes"]


# ---- Versions ----------------------------------------------------------------------

def parse_version(text: str) -> tuple[int, ...]:
    """"v0.2.10" -> (0, 2, 10). Anything after a non-digit part is ignored."""
    parts = []
    for piece in text.strip().lstrip("vV").split("."):
        digits = ""
        for c in piece:                 # leading digits only: "0rc1" -> 0
            if not c.isdigit():
                break
            digits += c
        if not digits:
            break
        parts.append(int(digits))
        if len(digits) < len(piece):    # "3.0rc1": stop after the 0
            break
    return tuple(parts)


def is_newer(version: str, than: str = __version__) -> bool:
    return parse_version(version) > parse_version(than)


# ---- Talking to GitHub -------------------------------------------------------------

def _request(url: str, accept: str) -> urllib.request.Request:
    request = net.request(url, accept, {"X-GitHub-Api-Version": "2022-11-28"})
    # Optional, only to raise GitHub's limit on how often it can be asked.
    key = os.environ.get("LUXTUNES_GITHUB_TOKEN", "").strip()
    if key:
        # Not passed on when GitHub redirects a download to its file storage.
        request.add_unredirected_header("Authorization", f"Bearer {key}")
    return request


def _open(request: urllib.request.Request, timeout: float = 30):
    return net.open_url(request, timeout=timeout)


@dataclass
class Asset:
    name: str
    url: str
    size: int = 0
    digest: str = ""           # "sha256:<hex>", as GitHub publishes it


@dataclass
class Release:
    version: str               # "0.3.0"
    tag: str                   # "v0.3.0"
    notes: str
    page: str                  # the release's page on github.com
    assets: list[Asset] = field(default_factory=list)

    def asset(self, kind_: str | None = None) -> Asset | None:
        """The download this copy needs: the AppImage or the .whl package."""
        wanted = kind_ or kind()
        if wanted == "mac":
            return next((a for a in self.assets if a.name == mac_asset_name()), None)
        suffix = {"appimage": ".AppImage", "windows": WINDOWS_SETUP_SUFFIX}.get(wanted, ".whl")
        return next((a for a in self.assets if a.name.endswith(suffix)), None)


def latest_release(*, approved: bool) -> Release:
    """The newest published release. Raises UpdateError (with what to do)."""
    net.require(approved, "Checking for updates")
    try:
        with _open(_request(LATEST, "application/vnd.github+json")) as response:
            data = json.loads(net.read_limited(response))
    except urllib.error.HTTPError as error:
        if error.code == 404:
            raise UpdateError("No LuxTunes release has been published yet.") from error
        if error.code in (403, 429):
            raise UpdateError("GitHub is busy or limiting how often it can be asked. "
                              "Try again in an hour.") from error
        raise UpdateError(f"GitHub answered {error.code}.") from error
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise UpdateError(f"Could not reach GitHub ({getattr(error, 'reason', error)}).") from error
    assets = [Asset(a["name"], a.get("browser_download_url") or a["url"], int(a.get("size") or 0),
                    str(a.get("digest") or ""))
              for a in data.get("assets") or [] if a.get("name")]
    tag = data.get("tag_name") or ""
    release = Release(version=tag.lstrip("vV"), tag=tag, notes=(data.get("body") or "").strip(),
                      page=data.get("html_url") or RELEASES_PAGE, assets=assets)
    if not release.asset("appimage") and not release.asset("installed"):
        raise UpdateError(f"The latest release ({tag or '?'}) has nothing to install yet. If it "
                          "was just published, GitHub may still be building it: try again in "
                          "a few minutes.")
    return release


def _expected_sha256(asset: Asset) -> str:
    algorithm, _, value = (asset.digest or "").partition(":")
    if algorithm.lower() != "sha256" or len(value) != 64:
        raise UpdateError("GitHub did not give a checksum for this download, so LuxTunes cannot "
                          f"check it. Download the new version from {RELEASES_PAGE} instead.")
    return value.lower()


def _fetch(asset: Asset, target: Path, progress=None) -> None:
    """Download `asset` into `target`, checking its size and SHA-256 digest."""
    expected = _expected_sha256(asset)
    limit = asset.size or MAX_DOWNLOAD
    digest = hashlib.sha256()
    try:
        with _open(_request(asset.url, "application/octet-stream"), timeout=120) as response, \
                open(target, "wb") as out:
            done = 0
            while chunk := response.read(256 * 1024):
                done += len(chunk)
                if done > limit:
                    raise UpdateError("The download was bigger than GitHub said it would be.")
                out.write(chunk)
                digest.update(chunk)
                if progress is not None:
                    progress(done, asset.size)
    except (urllib.error.URLError, OSError) as error:
        raise UpdateError(f"The download did not finish ({getattr(error, 'reason', error)}).") from error
    if not hmac.compare_digest(digest.hexdigest(), expected):
        raise UpdateError("The download does not match the checksum GitHub published for it, "
                          "so it was not installed. Try again later.")


def _checked_name(asset: Asset | None, prefix: str) -> Asset:
    if asset is None:
        raise UpdateError("This release does not have the download this copy needs yet. "
                          "Try again in a few minutes.")
    if "/" in asset.name or not asset.name.startswith(prefix):
        raise UpdateError(f"Unexpected file in the release: {asset.name}")
    if not net.allowed(asset.url):
        raise UpdateError(f"Unexpected download address in the release: {asset.url}")
    return asset


# ---- Windows: the installer ------------------------------------------------------------

def download_setup(release: Release, *, approved: bool, progress=None) -> Path:
    """Download the release's Windows installer (checked against GitHub's checksum);
    launcher() then runs it."""
    global _downloaded_setup
    net.require(approved, "Downloading an update")
    asset = _checked_name(release.asset("windows"), "LuxTunes-")
    target = Path(tempfile.mkdtemp(prefix="luxtunes-update-")) / asset.name
    _fetch(asset, target, progress)
    with open(target, "rb") as f:
        if f.read(2) != b"MZ":
            raise UpdateError("The downloaded file is not a Windows installer.")
    _downloaded_setup = target
    return target


# ---- Package (.whl) updates, for install.sh copies ----------------------------------

def download(release: Release, folder: Path, *, approved: bool, progress=None) -> Path:
    """Download the release's .whl package into `folder`."""
    net.require(approved, "Downloading an update")
    asset = _checked_name(release.asset("installed"), "luxtunes-")
    target = Path(folder) / asset.name
    _fetch(asset, target, progress)
    if not zipfile.is_zipfile(target):
        raise UpdateError("The downloaded file is not a LuxTunes package.")
    with zipfile.ZipFile(target) as wheel:
        if not any(n.startswith("luxtunes/") for n in wheel.namelist()):
            raise UpdateError("The downloaded file is not a LuxTunes package.")
    return target


def install(wheel: Path) -> None:
    """pip-install the package into this copy's own environment."""
    if not installed_copy():
        raise UpdateError("This copy of LuxTunes runs from its source folder: update it with "
                          "git pull instead.")
    try:
        result = subprocess.run([sys.executable, "-m", "pip", "install", "--upgrade", "--no-input",
                                 "--disable-pip-version-check", str(wheel)],
                                capture_output=True, text=True, timeout=1800)
    except (OSError, subprocess.SubprocessError) as error:
        raise UpdateError(f"Installing did not work: {error}") from error
    if result.returncode != 0:
        lines = [l for l in (result.stderr or result.stdout).splitlines() if l.strip()]
        raise UpdateError("Installing did not work:\n" + "\n".join(lines[-6:]))


# ---- AppImage updates --------------------------------------------------------------

def looks_like_appimage(path: Path) -> bool:
    """An x86-64 ELF program with the AppImage type 2 mark."""
    try:
        with open(path, "rb") as f:
            head = f.read(20)
    except OSError:
        return False
    return (len(head) == 20 and head[:4] == b"\x7fELF" and head[8:11] == b"AI\x02"
            and head[18:20] == b"\x3e\x00")


def replace_appimage(release: Release, current: Path, *, approved: bool, progress=None) -> Path:
    """Download the new AppImage next to `current` and swap it in.

    The running app keeps working (it still holds the old file open); the new
    version starts on the next launch. If anything goes wrong the old file is
    left as it was.
    """
    net.require(approved, "Downloading an update")
    asset = _checked_name(release.asset("appimage"), "LuxTunes")
    folder = current.parent
    if not os.access(folder, os.W_OK):
        raise UpdateError(f"LuxTunes cannot write to {folder}, so it cannot update itself there. "
                          f"Download the new version from {RELEASES_PAGE} instead.")
    fd, temp = tempfile.mkstemp(prefix=".LuxTunes-update-", suffix=".AppImage", dir=folder)
    os.close(fd)
    temp = Path(temp)
    try:
        _fetch(asset, temp, progress)
        if not looks_like_appimage(temp):
            raise UpdateError("The downloaded file is not a LuxTunes AppImage.")
        temp.chmod(0o755)
        os.replace(temp, current)
    finally:
        temp.unlink(missing_ok=True)
    return current


# ---- Mac app updates ---------------------------------------------------------------

MAC_BUNDLE_ID = "io.github.metric-ambient.luxtunes"


def unpacked_mac_app(folder: Path) -> Path:
    """The LuxTunes.app unpacked into `folder`, checked to be LuxTunes."""
    import plistlib
    app = folder / "LuxTunes.app"
    try:
        with open(app / "Contents" / "Info.plist", "rb") as handle:
            info = plistlib.load(handle)
    except (OSError, ValueError) as error:
        raise UpdateError("The download is not a LuxTunes app.") from error
    if info.get("CFBundleIdentifier") != MAC_BUNDLE_ID \
            or not (app / "Contents" / "MacOS" / "LuxTunes").is_file():
        raise UpdateError("The download is not a LuxTunes app.")
    return app


def replace_mac_app(release: Release, current: Path, *, approved: bool, progress=None,
                    installing=None) -> Path:
    """Download the new LuxTunes.app and swap it in for `current`.

    The running app keeps working until it closes; the old LuxTunes.app is
    moved to the temporary folder rather than deleted at once, since the
    running copy may still load files from it. If anything goes wrong, the
    old app stays where it was."""
    net.require(approved, "Downloading an update")
    asset = _checked_name(release.asset("mac"), "LuxTunes-macOS-")
    folder = current.parent
    if not os.access(folder, os.W_OK):
        raise UpdateError(f"LuxTunes cannot write to {folder}, so it cannot update itself there. "
                          f"Download the new version from {RELEASES_PAGE} instead.")
    work = Path(tempfile.mkdtemp(prefix=".LuxTunes-update-", dir=folder))
    download = work / asset.name
    try:
        _fetch(asset, download, progress)
        if installing is not None:
            installing()
        unpacked = work / "new"
        try:
            subprocess.run(["/usr/bin/ditto", "-x", "-k", str(download), str(unpacked)],
                           check=True, capture_output=True, timeout=600)
        except (OSError, subprocess.SubprocessError) as error:
            raise UpdateError(f"The download could not be unpacked ({error}).") from error
        new = unpacked_mac_app(unpacked)
        old = Path(tempfile.mkdtemp(prefix="LuxTunes-old-")) / "LuxTunes.app"
        try:
            os.rename(current, old)
        except OSError:                          # (another disk: keep it beside the new one)
            old = work / "LuxTunes-old.app"
            os.rename(current, old)
        try:
            os.rename(new, current)
        except OSError as error:
            os.rename(old, current)
            raise UpdateError(f"The new version could not be put in place ({error}).") from error
    finally:
        shutil.rmtree(work / "new", ignore_errors=True)
        download.unlink(missing_ok=True)
        try:
            work.rmdir()                         # (left if the old app had to stay in it)
        except OSError:
            pass
    return current


# ---- Either kind ---------------------------------------------------------------------

def download_and_install(release: Release, *, approved: bool, progress=None,
                         installing=None) -> None:
    """Update this copy, whichever kind it is. installing() is called once the
    download is done and the install step starts."""
    if kind() == "windows":
        download_setup(release, approved=approved, progress=progress)
        return
    app = running_mac_app()
    if app:
        replace_mac_app(release, app, approved=approved, progress=progress,
                        installing=installing)
        return
    appimage = running_appimage()
    if appimage:
        replace_appimage(release, appimage, approved=approved, progress=progress)
        return
    with tempfile.TemporaryDirectory(prefix="luxtunes-update-") as folder:
        wheel = download(release, Path(folder), approved=approved, progress=progress)
        if installing is not None:
            installing()
        install(wheel)
