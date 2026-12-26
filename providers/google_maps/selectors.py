"""
Google Maps Scraper Selectors Registry (providers/google_maps/selectors.py)
Centralized dictionary of DOM selectors for Google Maps automation.
"""

NAME_SELECTORS = [
    "h1.DUwDvf", "h1.DUwif", "h1.fontHeadlineLarge", "div.lMbz3e h1",
    "h1[aria-label]", "div.section-hero-header-title", "h1", "div.fontHeadlineLarge", "[role=heading][aria-level='1']"
]

PHONE_SELECTORS = [
    "button[data-item-id*='phone:tel:']", "button[aria-label*='Phone:']",
    "button[data-tooltip*='phone']", "div.QS375b button[aria-label*='Phone']",
    "div[aria-label*='Phone:']", "a[href^='tel:']"
]

WEBSITE_SELECTORS = [
    "a[data-item-id='authority']", "a[aria-label*='Website:']",
    "a[aria-label*='website']", "a[data-tooltip*='website']"
]

RATING_SELECTORS = [
    "div.F7L825", "span.ceNzR", "span[aria-label*='stars']",
    "div[role='img'][aria-label*='stars']", "span.MW4350"
]

REVIEWS_SELECTORS = [
    "button[aria-label*='reviews']", "span[aria-label*='reviews']",
    "button[jsaction*='review']"
]

HOURS_SELECTORS = [
    "button[data-item-id='oh']", "div[aria-label*='Hours']",
    "button[aria-label*='Open']", "button[aria-label*='Closed']", "div.t33v2"
]
CATEGORY_SELECTORS = ["button[jsaction*='category']", "button.Dkftq", "span.fontBodyMedium button"]
ADDRESS_SELECTORS = ["button[data-item-id='address']", "button[aria-label*='Address:']",
                     "div[aria-label*='Address:']", "button[aria-label*='address']"]
SEARCH_SELECTORS = ["input#searchboxinput", "input[role=combobox]", "input[aria-label*='Search']"]
PLACE_SELECTORS = ["a[href*='/maps/place/']", "[role=link][href*='place/']"]
FEED = ", ".join([*PLACE_SELECTORS, "[role=feed]"])


def first_match(page, chain: list[str], *, many: bool = False):
    for selector in chain:
        result = page.query_selector_all(selector) if many else page.query_selector(selector)
        if result:
            return result
    return [] if many else None
