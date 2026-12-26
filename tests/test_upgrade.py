import sqlite3
from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest
import requests

import database.db as db
from database.upgrade import ensure_columns
from lead_signals import category_medians
from providers.google_maps.navigation import Paused, capture_pause, check_screen, checkpoint
from providers.google_maps.selectors import first_match
from providers.provider_manager import get_provider
from proxy_manager import ProxyManager, browser_proxy
import site_fetch
from site_fetch import Page
from website_crawler import crawl_single_website, extract_contacts_from_html


def test_pool_circuit_and_recovery(tmp_path, monkeypatch):
    path = tmp_path / "pool"
    path.write_text("localhost:1\nhttps://localhost:2\nsocks5://localhost:3\n")
    monkeypatch.setattr("proxy_manager.time.monotonic", lambda: 0)
    manager = ProxyManager(path, enabled=True)
    for scheme in ("http", "https", "socks5"):
        proxy = manager.get_proxy()
        assert proxy.startswith(scheme + "://")
        assert browser_proxy(proxy)["proxy"]["server"] == proxy
        manager.mark_bad(proxy)
    assert manager.get_proxy() is None
    monkeypatch.setattr("proxy_manager.time.monotonic", lambda: 16)
    proxy = manager.get_proxy()
    manager.mark_bad(proxy)
    assert manager.health[proxy] == 50 and manager.cooldown_map[proxy] == 46
    assert manager.get_proxy() != proxy
    assert ProxyManager(path, enabled=False).get_proxy() is None


def test_social_normalization():
    links = extract_contacts_from_html("""
      <a href="https://www.instagram.com/team/?q=1"></a>
      <a href="https://facebook.com/sharer.php"></a><a href="//m.facebook.com/team/"></a>
      <a href="https://twitter.com/team?tracking"></a><a href="https://youtube.com/@team"></a>
      <a href="https://linkedin.com/company/team/?x"></a>
      <a href="https://api.whatsapp.com/send?phone=%2B12025550112"></a>
    """)
    assert links["WhatsApp"] == "https://wa.me/12025550112"
    assert links["YouTube"] == "https://youtube.com/@team"
    assert links["Twitter/X"] == "https://x.com/team"
    assert links["Facebook"] == "https://facebook.com/team"
    assert links["Instagram"] == "https://instagram.com/team"
    assert links["LinkedIn"] == "https://linkedin.com/company/team"
    assert not extract_contacts_from_html('<a href="https://badinstagram.com/team">')['Instagram']


def test_homepage_observations(monkeypatch):
    html = """<title>Studio</title><meta name="viewport" content="width=device-width">
    <meta name="description" content="Learn"><meta property="og:title" content="Studio">
    <script type="application/ld+json">{}</script><h1>Studio</h1>
    <form><textarea></textarea></form><a href="#">Book now</a>"""
    pages = [Page("https://example.org", 200, html, 3.4), Page("", 200, "User-agent: *", 1),
             Page("", 404, "", 1)]
    monkeypatch.setattr("website_crawler.fetch", Mock(side_effect=pages))
    data = crawl_single_website("http://example.org")
    assert data["has_ssl"] and data["mobile_viewport"] and data["structured_data"]
    assert data["page_title"] == "Studio" and data["meta_description"] == "Learn"
    assert data["has_h1"] and data["open_graph"] and data["has_contact_form"]
    assert data["load_bucket"] == "slow" and not data["booking_cta"]
    assert data["robots_txt"] and not data["sitemap_xml"]


def test_http_first_cache_and_retry(tmp_path, monkeypatch):
    monkeypatch.setattr(site_fetch.config, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(site_fetch, "public_url", lambda url: True)
    monkeypatch.setattr(site_fetch.time, "sleep", Mock())
    render = Mock(return_value="<h1>Rendered</h1>")
    monkeypatch.setattr(site_fetch, "render", render)

    def response(code, text=b""):
        result = MagicMock()
        result.__enter__.return_value = result
        result.status_code = code
        result.is_redirect = False
        result.iter_content.return_value = [text]
        result.encoding = "utf8"
        return result
    get = Mock(side_effect=[response(429), requests.Timeout(), response(200, b"<h1>Ready</h1>"),
                            response(200, b"<div id=root></div><script></script>")])
    monkeypatch.setattr(requests.Session, "get", get)
    for _ in range(2):
        assert site_fetch.fetch("https://example.org").text == "<h1>Ready</h1>"
    assert get.call_count == 3 and not render.called
    assert "Rendered" in site_fetch.fetch("https://example.org/app").text
    render.assert_called_once()


def test_upgrade_existing_database_and_sources(tmp_path):
    with sqlite3.connect(tmp_path / "legacy.sqlite3") as conn:
        conn.executescript(Path("database/schema.sql").read_text())
        conn.execute("INSERT INTO businesses(name,category,reviews) VALUES('Legacy','Studio',4)")
        conn.execute("INSERT INTO businesses(name,category,reviews) VALUES('Other','Studio',20)")
        ensure_columns(conn)
        ensure_columns(conn)
        assert category_medians(conn)["studio"] == 12
        assert conn.execute("SELECT name,source FROM businesses WHERE id=1").fetchone() == ("Legacy", "GOOGLE_MAPS")
        for source in ("DIRECTORY_SEO", "MANUAL_SOCIAL"):
            provider = get_provider(source)
            row = {"name": "New", "external_id": "id", "links": ["https://instagram.com/new"]}
            assert provider.ingest(conn, row) == provider.ingest(conn, row)
        assert conn.execute("SELECT count(*) FROM businesses").fetchone()[0] == 4


def test_pause_and_resume(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_FILE", str(tmp_path / "db.sqlite3"))
    db.init_db()
    url = "https://example.org/place"
    db.save_urls_to_queue([url], "Clinic", "City")
    page = Mock(url="https://consent.google.com/")
    page.query_selector.side_effect = [None, "found"]
    assert first_match(page, ["first", "second"]) == "found"
    with pytest.raises(Paused), capture_pause(lambda reason: checkpoint(page, "Clinic", "City", 7, url, reason)):
        check_screen(page)
    page.screenshot.assert_called_once()
    assert db.get_pending_queue_items("Clinic", "City") == [url]
    assert not db.is_url_processed_in_db(url)
    db.save_business_to_db({"Business Name": "Clinic", "Google Maps Link": url, "has_ssl": False,
                            "Website": "http://example.org", "YouTube": "https://youtube.com/@clinic"})
    with db.get_connection() as conn:
        assert conn.execute("SELECT status FROM resume_state").fetchone()[0] == "paused"
        lead = conn.execute("SELECT * FROM businesses").fetchone()
        assert lead["youtube"] and "NO_SSL" in lead["gap_flags"]
    assert db.is_url_processed_in_db(url)
