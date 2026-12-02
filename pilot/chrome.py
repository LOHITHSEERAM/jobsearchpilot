"""The pilot's own Chrome: one persistent profile, logged in to Naukri and Instahyre.

Every automated visit (applying to ATS forms, reading Naukri, applying on the
portals) launches this profile through Playwright, so the portal logins made once
with `pilot login` carry over to the 9:00 run.

Two details keep that working:
- The login window is a plain Chrome, not a Playwright one: Google refuses
  "Sign in with Google" in a browser flagged as automated.
- Playwright starts Chrome with --use-mock-keychain on macOS, which encrypts the
  cookie store with a fixed key instead of the macOS keychain. The login window
  must use the same flag or the automated runs cannot read its cookies.

Sai's everyday Chrome profile is never used: Chrome refuses automation on its
default profile, and it is locked while he browses.
"""
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROFILE = ROOT / "chrome-profiles" / "apply"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
LOGIN_PAGES = ["https://www.naukri.com/nlogin/login", "https://www.instahyre.com/login/"]


def launch(play, headless=False):
    """A Playwright context on the pilot's profile (its logins included)."""
    PROFILE.mkdir(parents=True, exist_ok=True)
    return play.chromium.launch_persistent_context(
        str(PROFILE), channel="chrome", headless=headless,
        viewport={"width": 1280, "height": 900}, locale="en-IN", timezone_id="Asia/Kolkata")


def in_use(profile=PROFILE):
    """True while some Chrome holds the profile (a second launch would fail)."""
    lock = Path(profile) / "SingletonLock"
    if not lock.is_symlink():
        return False
    try:
        pid = int(os.readlink(lock).rsplit("-", 1)[-1])
        os.kill(pid, 0)
        return True
    except (ValueError, OSError):
        return False


def login_command(urls=LOGIN_PAGES, profile=PROFILE, chrome=CHROME):
    return [chrome, f"--user-data-dir={profile}", "--use-mock-keychain", "--no-first-run",
            "--no-default-browser-check", *urls]


def open_for_login(urls=LOGIN_PAGES):
    """Open a plain Chrome window on the pilot's profile and wait until it is quit."""
    PROFILE.mkdir(parents=True, exist_ok=True)
    return subprocess.run(login_command(urls), stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, check=False).returncode
