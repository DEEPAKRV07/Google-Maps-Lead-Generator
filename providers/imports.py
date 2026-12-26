"""Import authorized directory exports and manually collected social profiles."""
import sqlite3

from database.upgrade import ensure_columns
from lead_signals import save_signals
from providers.base_provider import BaseProvider
from validator import normalize_url, phone_digits, social_links, validate_email_address


class ImportProvider(BaseProvider):
    def __init__(self, source: str, records=()):
        if source not in ("DIRECTORY_SEO", "MANUAL_SOCIAL"):
            raise ValueError("Unknown source")
        super().__init__(source)
        self.records = records

    def search(self, category: str, location: str) -> list[dict]:
        return [r for r in self.records if r.get("category") == category and r.get("location") == location]

    def extract_details(self, place_item: dict) -> dict:
        name = place_item["name"].strip()
        key = place_item["external_id"].strip()
        if not name or not key:
            raise ValueError("Name and stable external ID required")
        site = normalize_url(place_item.get("website"))
        links = social_links([site, *place_item.get("links", [])])
        return {"source": self.name, "source_key": f"{self.name}:{key}", "name": name,
                "category": place_item.get("category", ""), "location": place_item.get("location", ""),
                "website": "" if social_links([site]) else site,
                "phone": phone_digits(place_item.get("phone")), "email": validate_email_address(place_item.get("email")),
                "instagram": links.get("Instagram", ""), "facebook": links.get("Facebook", ""),
                "youtube": links.get("YouTube", ""), "linkedin": links.get("LinkedIn", ""),
                "twitter": links.get("Twitter/X", ""), "whatsapp": links.get("WhatsApp", "")}

    def ingest(self, conn: sqlite3.Connection, record: dict) -> int:
        row = self.extract_details(record)
        ensure_columns(conn)
        conn.execute("""INSERT INTO businesses(source,source_key,name,category,location,website,
            phone,email,instagram,facebook,youtube,linkedin,twitter,whatsapp,rating,reviews)
            VALUES(:source,:source_key,:name,:category,:location,:website,:phone,:email,:instagram,
                   :facebook,:youtube,:linkedin,:twitter,:whatsapp,0,0)
            ON CONFLICT(source_key) DO NOTHING""", row)
        lead_id = conn.execute("SELECT id FROM businesses WHERE source_key=?", (row["source_key"],)).fetchone()[0]
        if conn.execute("SELECT changes()").fetchone()[0]:
            save_signals(conn, {**row, "id": lead_id})
        return lead_id
