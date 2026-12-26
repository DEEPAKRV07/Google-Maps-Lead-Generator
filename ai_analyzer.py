"""Export the same profile-based recommendations as the team API."""

import os
import pandas as pd
import config
import logger
from lead_signals import qualify
import database.db as db

AI_EXPORT_FILE = os.path.join(config.OUTPUTS_DIR, "ai_lead_pitches.xlsx")


def analyze_lead_needs(lead):
    """
    Analyzes a single lead and returns explainable service recommendations.
    """
    website = lead.get("Website", "")
    email = lead.get("Email", "")
    phone = lead.get("Phone", "")
    rating = float(lead.get("Rating", 0) or 0)
    reviews = int(lead.get("Reviews", 0) or 0)
    instagram = lead.get("Instagram", "")
    facebook = lead.get("Facebook", "")

    if str(website).lower() in ("none", "n/a", "no website"):
        website = ""
    if website.startswith("http://") and lead.get("has_ssl") is None:
        lead = {**lead, "has_ssl": 0}
    confidence = 85 + (10 if not website else 5 if website.startswith("http://") else 0)
    signals = qualify({**lead, "name": lead.get("Business Name"), "website": website,
                       "reviews": reviews, "rating": rating, "instagram": instagram,
                       "facebook": facebook, "linkedin": lead.get("LinkedIn"),
                       "youtube": lead.get("YouTube") or lead.get("youtube"), "twitter": lead.get("Twitter/X"), "whatsapp": lead.get("WhatsApp")})
    return {
        **{key: signals[key] for key in
           ("gap_flags", "what_they_lack", "pitch_statement", "recommended_service")},
        "Business Name": lead.get("Business Name", ""),
        "Phone": phone,
        "Website": website,
        "Confidence Score": f"{confidence}%",
        "Identified Digital Gaps": signals["what_they_lack"],
        "Recommended Pitch": signals["pitch_statement"],
        "Priority Level": lead.get("Priority Level", "D"),
        "Next Action": lead.get("Next Action", "")
    }


def analyze_all_leads():
    """
    Queries SQLite Master DB, runs AI analysis on all leads, and exports outputs/ai_lead_pitches.xlsx.
    """
    leads = db.get_all_businesses_from_db()
    if not leads:
        return

    analyzed = [analyze_lead_needs(l) for l in leads]
    df = pd.DataFrame(analyzed)

    try:
        df.to_excel(AI_EXPORT_FILE, index=False, engine='openpyxl')
        logger.info("database", f"Generated AI Need Analysis report: {AI_EXPORT_FILE}")
    except Exception as e:
        logger.error("database", f"Generate AI analysis report error: {type(e).__name__}")
