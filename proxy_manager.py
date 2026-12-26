"""
Optional Proxy Manager & Rotation Pool (proxy_manager.py)
Disabled by default (PROXY_ENABLED = False).
Supports residential/datacenter proxies, health checks, cooldowns, and auto-rotation.
"""

import os
from threading import Lock
from urllib.parse import urlsplit, unquote
import time
import logger
import config

PROXIES_FILE = "proxies.txt"


class ProxyManager:
    """
    Manages a pool of HTTP/HTTPS/SOCKS5 proxies with rotation and health tracking.
    """
    def __init__(self, proxy_file=PROXIES_FILE, enabled=None):
        self.enabled = config.PROXY_ENABLED if enabled is None else enabled
        self.lock = Lock()
        self.failures = {}
        self.health = {}
        self.proxies = []
        self.bad_proxies = set()
        self.cooldown_map = {}
        self.load_proxies(proxy_file)

    def load_proxies(self, proxy_file):
        if not self.enabled:
            return

        if os.path.exists(proxy_file):
            try:
                with open(proxy_file, 'r', encoding='utf-8') as f:
                    for line in f:
                        p = line.strip()
                        if p and not p.startswith("#"):
                            if not p.startswith("http://") and not p.startswith("https://") and not p.startswith("socks5://"):
                                p = "http://" + p
                            try:
                                parts = urlsplit(p)
                                if parts.hostname and parts.port and p not in self.proxies:
                                    self.proxies.append(p)
                                    self.health[p] = 100
                            except ValueError:
                                logger.warning("scraper", "Skipping invalid proxy entry")
                if self.proxies:
                    logger.info("scraper", f"[PROXY] Loaded {len(self.proxies)} proxies from {proxy_file}")
            except Exception as e:
                logger.warning("scraper", f"[PROXY] Could not read proxies file: {e}")

    def get_proxy(self) -> str | None:
        with self.lock:
            now = time.monotonic()
            available = [p for p in self.proxies if self.cooldown_map.get(p, 0) <= now]
            if not self.enabled or not available:
                return None
            proxy = max(available, key=self.health.get)
            self.bad_proxies.discard(proxy)
            self.proxies.remove(proxy)
            self.proxies.append(proxy)
            return proxy

    def mark_bad(self, proxy_str: str | None) -> None:
        if proxy_str:
            with self.lock:
                count = min(7, self.failures.get(proxy_str, 0) + 1)
                self.failures[proxy_str] = count
                self.health[proxy_str] = max(0, 100 - 25 * count)
                self.bad_proxies.add(proxy_str)
                self.cooldown_map[proxy_str] = time.monotonic() + 15 * 2 ** (count - 1)
            logger.warning("scraper", "Proxy cooling down")

    def mark_good(self, proxy: str | None) -> None:
        if proxy:
            with self.lock:
                if self.cooldown_map.get(proxy, 0) <= time.monotonic():
                    self.health[proxy] = 100
                    self.failures[proxy] = 0


pool = ProxyManager()


def browser_proxy(proxy: str | None) -> dict:
    if not proxy:
        return {}
    parts = urlsplit(proxy)
    settings = {"server": f"{parts.scheme}://{parts.netloc.split('@')[-1]}"}
    if parts.username:
        settings.update(username=unquote(parts.username), password=unquote(parts.password or ""))
    return {"proxy": settings}


def get_requests_proxy_dict(proxy_url):
    if not proxy_url:
        return None
    return {
        "http": proxy_url,
        "https": proxy_url
    }
