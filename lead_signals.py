"""Shared, offline qualification. A NULL observation is never a failed check."""
import json
import re
import sqlite3
from collections import defaultdict
from statistics import median

WEB = "Website Design & Development"
SEO = "SEO & Local Search Optimization"
SOCIAL = "Social Media Management & Handles Setup"
MARKETING = "Marketing Systems"
AUTOMATION = "Business Automation & Operations"
SERVICES = {WEB: "web_dev", SEO: "seo_growth", SOCIAL: "social_media",
            MARKETING: "marketing", AUTOMATION: "automation"}

# Each statement describes only what was observed, not a claim about the whole business.
GAPS = {
    "NO_WEBSITE": (WEB, "I couldn't find a website on your listing", "build a mobile site with a direct enquiry link"),
    "NO_SSL": (WEB, "Your homepage didn't load securely", "set up secure browsing for visitors"),
    "NO_MOBILE_VIEWPORT": (WEB, "Your page lacks a mobile screen setting", "make the page easier to read on phones"),
    "MISSING_SEO_META": (SEO, "Your homepage is missing a search title or description", "write a clearer search preview"),
    "NO_H1": (SEO, "I couldn't find a main heading on your homepage", "highlight your core service for search visitors"),
    "LOW_REVIEWS": (SEO, "Your listing has fewer reviews than the category median", "set up a review request after each visit"),
    "NO_BOOKING_CTA": (AUTOMATION, "I couldn't find a clear enquiry or booking link on your homepage", "add a one-tap booking flow"),
    "NO_CONTACT_FORM": (AUTOMATION, "I didn't see an enquiry form on your homepage", "route new enquiries straight to your team"),
    "NO_WHATSAPP": (MARKETING, "I didn't see a WhatsApp chat link", "add click-to-chat and track enquiries"),
    "NO_SOCIAL_LINKS": (SOCIAL, "I couldn't find links to your social profiles", "connect your profiles to your listing"),
    "MISSING_SOCIAL_HANDLES": (SOCIAL, "I couldn't find all your social links", "make the right profiles easier for customers to find"),
    "SLOW_PAGE": (WEB, "Your homepage took over three seconds in our check", "speed up the first view"),
    "NO_OPEN_GRAPH": (MARKETING, "Your page lacks social preview tags", "create a branded preview for shared links"),
    "NO_STRUCTURED_DATA": (SEO, "I didn't see business data marked up for search engines", "add searchable business details"),
    "NO_SITEMAP": (SEO, "I couldn't find a sitemap at the usual address", "help search engines discover your pages"),
    "NO_ROBOTS": (SEO, "I couldn't find instructions for search crawlers", "review how search engines access your site"),
}
CHECKS = {"has_ssl": "NO_SSL", "mobile_viewport": "NO_MOBILE_VIEWPORT",
          "has_h1": "NO_H1", "booking_cta": "NO_BOOKING_CTA",
          "has_contact_form": "NO_CONTACT_FORM", "open_graph": "NO_OPEN_GRAPH",
          "structured_data": "NO_STRUCTURED_DATA", "robots_txt": "NO_ROBOTS",
          "sitemap_xml": "NO_SITEMAP"}


def category_medians(conn: sqlite3.Connection) -> dict[str, float]:
    groups = defaultdict(list)
    for category, reviews in conn.execute(
        "SELECT lower(trim(category)),reviews FROM businesses WHERE category <> '' "
        "AND typeof(reviews) IN ('integer','real') AND source='GOOGLE_MAPS'"
    ):
        groups[category].append(reviews)
    return {key: median(values) for key, values in groups.items() if len(values) > 1}


def qualify(row: dict, benchmark: float | None = None) -> dict:
    inbound = row.get("source") in ("WEBSITE_FORM", "WHATSAPP")
    website = (row.get("website") or "").strip()
    flags = set()
    if not website and not inbound:
        flags.add("NO_WEBSITE")
    if website:
        flags.update(flag for key, flag in CHECKS.items() if row.get(key) == 0)
        if any(row.get(key) == "" for key in ("page_title", "meta_description")):
            flags.add("MISSING_SEO_META")
        if row.get("load_bucket") == "slow":
            flags.add("SLOW_PAGE")
    if (row.get("source", "GOOGLE_MAPS") == "GOOGLE_MAPS" and benchmark is not None
            and isinstance(row.get("reviews"), (int, float)) and row["reviews"] < benchmark):
        flags.add("LOW_REVIEWS")
    missing_profiles = []
    if not inbound and (not website or row.get("page_title") is not None):
        missing_profiles = [label for label in ("Instagram", "Facebook", "LinkedIn", "YouTube")
                            if not row.get(label.lower())]
        if not any(row.get(key) for key in ("instagram", "facebook", "linkedin", "youtube", "twitter")):
            flags.add("NO_SOCIAL_LINKS")
        elif missing_profiles:
            flags.add("MISSING_SOCIAL_HANDLES")
        if not row.get("whatsapp"):
            flags.add("NO_WHATSAPP")
    ordered = [key for key in GAPS if key in flags]
    matches = list(dict.fromkeys(SERVICES[GAPS[key][0]] for key in ordered))
    points = [GAPS[key][1] for key in ordered]
    if "MISSING_SOCIAL_HANDLES" in ordered:
        points[ordered.index("MISSING_SOCIAL_HANDLES")] = "No links found for " + ", ".join(missing_profiles)
    name = row.get("name") or "there"
    if ordered:
        service, problem, solution = GAPS[ordered[0]]
        problem = problem.replace("Your ", "your ", 1)
        pitch = f"Hi {name}, {problem}. Could FORCRUX help you {solution}?"
    else:
        service = "Discovery"
        pitch = f"Hi {name}, how are you handling new enquiries? FORCRUX can help your team follow up faster."
    if inbound:
        interests = {WEB: r"website|web design|redesign", SEO: r"seo|local search|google maps",
                     SOCIAL: r"social media|instagram|linkedin", MARKETING: r"marketing|campaign",
                     AUTOMATION: r"automation|booking|crm|workflow"}
        requested = [label for label, pattern in interests.items()
                     if re.search(pattern, row.get("message") or "", re.I)]
        if requested:
            service = requested[0]
            matches = [SERVICES[label] for label in requested]
            points = ["Enquiry about " + label for label in requested]
        topic = service if requested else "your goals"
        pitch = f"Hi {row.get('contact_name') or name}, thanks for reaching out to FORCRUX. Can we discuss {topic} and next steps?"
    reviews = row.get("reviews") or 0
    score = 9 if inbound else min(10, 3 + 2 * (reviews >= 15) + (reviews >= 100)
                                  + ((row.get("rating") or 0) >= 4)
                                  + min(3, len(matches)) + ("NO_WEBSITE" in flags))
    return {"gap_flags": ordered, "what_they_lack": "\n".join(f"• {p}" for p in points)
            or ("Inbound enquiry. Confirm needs." if inbound else "No confirmed gaps yet."),
            "recommended_service": service, "pitch_statement": pitch,
            "service_match": matches, "fit_score": score}


def save_signals(conn: sqlite3.Connection, row: dict, benchmark: float | None = None) -> dict:
    result = qualify(row, benchmark)
    values = {k: json.dumps(v) if isinstance(v, list) else v for k, v in result.items()}
    conn.execute("""UPDATE businesses SET gap_flags=:gap_flags, what_they_lack=:what_they_lack,
        recommended_service=:recommended_service, pitch_statement=:pitch_statement,
        fit_score=:fit_score, service_match=:service_match,
        priority_score=CASE WHEN coalesce(priority_score,0)=0 OR priority_score=fit_score*10
            THEN :fit_score*10 ELSE priority_score END
        WHERE id=:id""", {**values, "id": row["id"]})
    return result
