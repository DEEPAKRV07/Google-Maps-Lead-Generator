"""
Multithreaded Website Enrichment & Worker Queue Module (website_crawler.py)
Crawls business websites concurrently using ThreadPoolExecutor(max_workers=MAX_WORKERS)
without blocking the main Google Maps scraper.
"""

import re
from urllib.parse import urljoin
from database.upgrade import SEO_COLUMNS
from site_fetch import Page, fetch
from bs4 import BeautifulSoup
from concurrent.futures import ThreadPoolExecutor, as_completed
import config
import logger
import validator
import database.db as db


def extract_contacts_from_html(html_text: str) -> dict[str, str]:
    """
    Extracts emails, social links, and WhatsApp from raw HTML.
    """
    contacts = {
        "Email": "",
        "WhatsApp": "",
        "Facebook": "",
        "Instagram": "",
        "LinkedIn": "",
        "Twitter/X": "",
        "YouTube": "",
        "Contact Form": ""
    }
    if not html_text:
        return contacts

    soup = BeautifulSoup(html_text, "html.parser")

    # Email extraction
    emails = set()
    for mailto in soup.select('a[href^="mailto:"]'):
        href = mailto.get('href', '')
        e = href.replace('mailto:', '').split('?')[0].strip()
        v_e = validator.validate_email_address(e)
        if v_e:
            emails.add(v_e)

    text_emails = re.findall(r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}', html_text)
    for e in text_emails:
        v_e = validator.validate_email_address(e)
        if v_e:
            emails.add(v_e)

    if emails:
        contacts["Email"] = sorted(emails)[0]

    contacts.update(validator.social_links(a["href"] for a in soup.select("a[href]")))
    for a in soup.select("a[href]"):
        if any(k in a["href"].lower() for k in ("contact", "get-in-touch", "reach-us")):
            contacts["Contact Form"] = a["href"]
            break
    return contacts


def extract_seo(page: Page) -> dict:
    soup = BeautifulSoup(page.text, "html.parser")
    meta = {m.get("name", "").lower(): m.get("content", "").strip() for m in soup.select("meta[name]")}
    cta = False
    for a in soup.select("a[href]"):
        href = a["href"].strip()
        if not href or href.lower().startswith(("javascript:", "data:")):
            continue
        if href.startswith("#") and not soup.find(id=href[1:]):
            continue
        if re.search(r"\b(book|contact|schedule|quote|appointment|call|enquire)|tel:|mailto:|wa\.me/",
                     f"{href} {a.get_text(' ', strip=True)}", re.I):
            cta = True
            break
    form = any(f.select_one("textarea, input[type=email], input[type=tel]") and
               not f.get("action", "").lower().startswith(("#", "javascript:"))
               for f in soup.select("form"))
    return {
        "has_ssl": page.url.startswith("https://"), "mobile_viewport": bool(meta.get("viewport")),
        "page_title": soup.title.get_text(strip=True)[:300] if soup.title else "",
        "meta_description": meta.get("description", "")[:600],
        "has_h1": any(h.get_text(strip=True) for h in soup.select("h1")),
        "load_bucket": "fast" if page.seconds < 1 else "slow" if page.seconds > 3 else "normal",
        "open_graph": bool(soup.select_one('meta[property^="og:"][content]')),
        "structured_data": bool(soup.select_one('script[type="application/ld+json"]')),
        "booking_cta": cta, "has_contact_form": form,
    }


def resource_present(page: Page, pattern: str) -> bool | None:
    if page.status == 200:
        return bool(re.search(pattern, page.text, re.I | re.M))
    return False if page.status in (404, 410) else None


def crawl_single_website(website_url: str, timeout: int = 10) -> dict:
    url = validator.normalize_url(website_url)
    contacts = extract_contacts_from_html("")
    if not url:
        return {**contacts, "Status": "No Website"}
    page = fetch(url, timeout)
    if page.status != 200:
        status = {408: "Timeout", 495: "SSL Error", 0: "Failed"}.get(page.status, f"Broken ({page.status})")
        return {**contacts, "Status": status, **({"has_ssl": False} if page.status == 495 else {})}
    contacts = extract_contacts_from_html(page.text)
    contacts.update(extract_seo(page))
    contacts["robots_txt"] = resource_present(fetch(urljoin(page.url, "/robots.txt"), 4, html=False),
                                              r"^\s*(user-agent|sitemap)\s*:")
    contacts["sitemap_xml"] = resource_present(fetch(urljoin(page.url, "/sitemap.xml"), 4, html=False),
                                               r"<(urlset|sitemapindex)\b")
    if contacts["Contact Form"]:
        contacts["Contact Form"] = urljoin(page.url, contacts["Contact Form"])
    elif contacts["has_contact_form"]:
        contacts["Contact Form"] = page.url
    return {**contacts, "Status": "Success"}


def worker_task(lead_item, worker_id):
    """
    Worker task executed in thread pool.
    """
    website = lead_item.get("Website", "")
    maps_link = lead_item.get("Google Maps Link", "")

    if not website:
        return lead_item

    contacts = crawl_single_website(website)
    lead_item.update({k: contacts[k] for k in SEO_COLUMNS if k in contacts})
    for k in ["YouTube", "Email", "WhatsApp", "Facebook", "Instagram", "LinkedIn", "Twitter/X", "Contact Form"]:
        if contacts.get(k) and not lead_item.get(k):
            lead_item[k] = contacts[k]

    lead_item["Website Status"] = contacts.get("Status", "Checked")

    # Update in SQLite Master DB
    cleaned = validator.process_raw_lead(lead_item)
    db.save_business_to_db(cleaned)
    db.update_queue_item(maps_link, lead_item.get("Category", ""), lead_item.get("Location", ""), "completed")

    logger.info("website", f"[{worker_id}] Enriched website for {lead_item.get('Business Name')}")
    return lead_item


def enrich_leads_multithreaded(leads_list, max_workers=None):
    """
    Enriches a batch of leads concurrently using ThreadPoolExecutor.
    """
    if not max_workers:
        max_workers = getattr(config, "MAX_WORKERS", 4)

    logger.info("website", f"Starting multithreaded website enrichment with MAX_WORKERS={max_workers}...")
    enriched_leads = []

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_map = {}
        for idx, lead in enumerate(leads_list):
            w_id = f"Worker-{(idx % max_workers) + 1}"
            future = executor.submit(worker_task, lead, w_id)
            future_map[future] = lead

        for future in as_completed(future_map):
            try:
                res = future.result()
                enriched_leads.append(res)
            except Exception as e:
                logger.error("website", f"Worker execution error: {e}")

    return enriched_leads
