"""HTTP-first fetcher shared by crawler workers and CLI enrichment."""
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from threading import get_ident
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from public_web import public_url
import antidetect
import config
import logger
from proxy_manager import browser_proxy, get_requests_proxy_dict, pool


@dataclass
class Page:
    url: str
    status: int
    text: str
    seconds: float


def render(url: str, timeout: int, proxy: str | None) -> str:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as engine:
        browser = engine.chromium.launch(headless=True, **browser_proxy(proxy))
        page = browser.new_page(service_workers="block")
        page.route("**/*", lambda route: route.continue_() if public_url(route.request.url) else route.abort())
        response = page.goto(url, wait_until="domcontentloaded", timeout=timeout * 1000)
        if not response or not response.ok:
            return ""
        page.wait_for_function("document.body && document.body.innerText.trim().length > 0",
                               timeout=timeout * 1000)
        return page.content()


def shell(html: str) -> bool:
    soup = BeautifulSoup(html, "html.parser")
    body = soup.body or soup
    text = body.get_text(strip=True).lower()
    return not body.select_one("a[href], form, h1") and (
        not text or (soup.script is not None and (len(text) < 25 or "enable javascript" in text))
    )


def fetch(url: str, timeout: int = 8, *, html: bool = True) -> Page:
    key = hashlib.sha256(f"{html}:{url}".encode()).hexdigest()
    cache = Path(config.CACHE_DIR, key + ".json")
    try:
        if time.time() - cache.stat().st_mtime < config.CACHE_TTL_SECONDS:
            return Page(**json.loads(cache.read_text(encoding="utf8")))
    except (OSError, TypeError, ValueError):
        pass
    last = 0
    for attempt in range(3):
        proxy = pool.get_proxy() if attempt < 2 else None
        if attempt or (pool.enabled and not proxy):
            time.sleep(antidetect.retry_delay(attempt))
        start = time.monotonic()
        target = url
        try:
            with requests.Session() as session:
                session.trust_env = False
                session.headers["User-Agent"] = antidetect.get_random_user_agent()
                for _ in range(5):
                    if not public_url(target):
                        return Page(url, 0, "", 0)
                    with session.get(target, timeout=timeout, allow_redirects=False, stream=True,
                                     proxies=get_requests_proxy_dict(proxy)) as resp:
                        last = resp.status_code
                        if resp.is_redirect:
                            target = urljoin(target, resp.headers["Location"])
                            continue
                        if last != 200:
                            break
                        data = bytearray()
                        for chunk in resp.iter_content(65536):
                            data.extend(chunk)
                            if len(data) > 3_000_000:
                                return Page(target, 413, "", 0)
                        text = data.decode(resp.encoding or "utf8", errors="replace")
                        break
            if last in (403, 429, 408) or last >= 500:
                pool.mark_bad(proxy)
                continue
            if last != 200:
                return Page(target, last, "", 0)
            pool.mark_good(proxy)
            if html and shell(text):
                # The Maps CLI already runs Playwright's sync loop in its own thread.
                try:
                    with ThreadPoolExecutor(max_workers=1) as worker:
                        text = worker.submit(render, target, timeout, proxy).result()
                    if not text or shell(text):
                        return Page(target, 0, "", 0)
                except Exception as exc:
                    logger.warning("website", f"Render unavailable ({type(exc).__name__})")
                    return Page(target, 0, "", 0)
            page = Page(target, last, text, time.monotonic() - start)
            if config.CACHE_TTL_SECONDS > 0:
                try:
                    tmp = cache.with_suffix(f".json.{get_ident()}")
                    tmp.write_text(json.dumps(asdict(page)), encoding="utf8")
                    tmp.replace(cache)
                except OSError:
                    logger.warning("website", "HTML cache unavailable")
            return page
        except requests.exceptions.SSLError:
            return Page(target, 495, "", 0)
        except requests.RequestException as exc:
            last = 408 if isinstance(exc, requests.Timeout) else 0
            pool.mark_bad(proxy)
    return Page(url, last, "", 0)
