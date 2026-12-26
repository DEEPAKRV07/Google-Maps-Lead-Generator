"""Shared, offline qualification. A NULL observation is never a failed check."""
import json
import sqlite3
from collections import defaultdict
from statistics import median

from brand_profile import load_profile, render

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
    profile = load_profile()
    company = profile["company_name"]
    offers = profile["offer_services"]
    rules = profile["gap_rules"]
    ordered = [code for code, rule in rules.items() if code in flags and rule["enabled"]]
    ordered.sort(key=lambda code: -rules[code]["weight"])
    labels = [render(rules[code]["label"], {"missing_profiles": ", ".join(missing_profiles)}) or code
              for code in ordered]
    # Count a service once even if several related checks fail.
    matches = {}
    weights = {}
    for index, code in enumerate(ordered):
        for offer in offers:
            if code in offer["ideal_gaps"]:
                matches.setdefault(offer["key"], (offer, index))
                weights.setdefault(offer["key"], rules[code]["weight"])
    name = row.get("name") or "there"
    if matches:
        first, index = next(iter(matches.values()))
        service = first["name"]
        problem = labels[index].replace("Your ", "your ", 1).rstrip(".")
        pitch = f"Hi {name}, {problem}. Could {company} help you {first['pitch_angle']}?"
    else:
        service = "Discovery"
        pitch = f"Hi {name}, could we discuss whether {company} can help with your current priorities?"
    if inbound:
        message = (row.get("message") or "").casefold()
        requested = [o for o in offers if any(word.casefold() in message
                     for word in [o["name"], *o.get("keywords", [])])]
        if requested:
            service = requested[0]["name"]
            matches = {o["key"]: (o, 0) for o in requested}
            labels = ["Enquiry about " + o["name"] for o in requested]
        topic = service if requested else "your goals"
        pitch = f"Hi {row.get('contact_name') or name}, thanks for reaching out to {company}. Can we discuss {topic} and next steps?"
    reviews = row.get("reviews") or 0
    score = 9 if inbound else min(10, 3 + 2 * (reviews >= 15) + (reviews >= 100)
                                  + ((row.get("rating") or 0) >= 4)
                                  + min(3, sum(weights.values())) + ("NO_WEBSITE" in ordered))
    return {"gap_flags": ordered, "what_they_lack": "\n".join(f"• {p}" for p in labels)
            or ("Inbound enquiry. Confirm needs." if inbound else "No confirmed gaps yet."),
            "recommended_service": service, "pitch_statement": pitch,
            "service_match": list(matches), "fit_score": score}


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
