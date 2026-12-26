"""Navigation errors never count as extracted businesses."""
import time
from contextlib import contextmanager
from pathlib import Path

import antidetect
import config
import database.db as db
import logger
from proxy_manager import browser_proxy, pool


class Paused(Exception):
    pass


def check_screen(page) -> None:
    if ("consent.google." in page.url or "/sorry/" in page.url or
            page.locator("form[action*='consent'], #captcha, iframe[src*='recaptcha'], "
                         "button:has-text('Accept all'), button:has-text('I agree')").first.is_visible()
            or page.get_by_text("unusual traffic", exact=False).first.is_visible()):
        raise Paused("consent or traffic challenge")


def checkpoint(page, category: str, location: str, index: int, url: str, reason: str) -> None:
    db.update_resume_item(category, location, index, url, "paused", last_error=reason)
    try:
        page.screenshot(path=str(Path(config.SCREENSHOTS_DIR, f"paused_{time.time_ns()}.png")))
    except Exception:
        logger.warning("scraper", "Screenshot unavailable")
    logger.warning("scraper", f"Paused at {index} ({reason}). Restart to retry.")


class MapsSession:
    def __init__(self, browser):
        self.browser = browser
        self.page = None
        self.proxy = None

    def navigate(self, url: str, timeout: int, settle: int, recycle: bool = False):
        for attempt in range(3):
            if attempt or recycle or self.page is None:
                if self.page:
                    self.page.context.close()
                    self.page = None
                self.proxy = pool.get_proxy() if attempt < 2 else None
            if attempt or (pool.enabled and not self.proxy):
                time.sleep(antidetect.retry_delay(attempt))
            try:
                if self.page is None:
                    context = self.browser.new_context(
                        viewport=antidetect.get_random_viewport(),
                        user_agent=antidetect.get_random_user_agent(), **browser_proxy(self.proxy))
                    self.page = context.new_page()
                response = self.page.goto(url, timeout=timeout)
                self.page.wait_for_timeout(settle)
                check_screen(self.page)
                if response and response.ok:
                    pool.mark_good(self.proxy)
                    return self.page
            except Paused:
                pool.mark_bad(self.proxy)
                raise
            except Exception as exc:
                logger.warning("scraper", f"Navigation failed ({type(exc).__name__})")
            pool.mark_bad(self.proxy)
        raise Paused("navigation retries exhausted")


@contextmanager
def capture_pause(save):
    try:
        yield
    except Paused as exc:
        save(str(exc))
        raise
