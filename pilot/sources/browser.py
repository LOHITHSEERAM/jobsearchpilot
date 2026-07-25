import random
import shutil
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

PROFILE_ROOT = Path(__file__).resolve().parent.parent.parent / "chrome-profiles"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class BudgetExceeded(RuntimeError):
    pass


class PageBudget:
    def __init__(self, limit):
        self.limit = limit
        self.used = 0

    @property
    def remaining(self):
        return self.limit - self.used

    def spend(self):
        if self.used >= self.limit:
            raise BudgetExceeded(f"page budget of {self.limit} exhausted")
        self.used += 1


def human_delay(lo=2.0, hi=5.0):
    time.sleep(random.uniform(lo, hi))


@contextmanager
def context(profile=None):
    from playwright.sync_api import sync_playwright

    if profile:
        directory = PROFILE_ROOT / profile
        directory.mkdir(parents=True, exist_ok=True)
        temporary = None
    else:
        temporary = tempfile.mkdtemp(prefix="pilot-clean-")
        directory = Path(temporary)

    with sync_playwright() as play:
        browser_context = play.chromium.launch_persistent_context(
            user_data_dir=str(directory),
            headless=False,
            viewport={"width": 1440, "height": 900},
            user_agent=USER_AGENT,
            locale="en-IN",
            timezone_id="Asia/Kolkata",
            args=["--disable-blink-features=AutomationControlled"],
        )
        browser_context.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
        )
        page = browser_context.pages[0] if browser_context.pages else browser_context.new_page()
        try:
            yield page
        finally:
            browser_context.close()

    if temporary:
        shutil.rmtree(temporary, ignore_errors=True)
