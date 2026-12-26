import sqlite3
import sys
from dotenv import load_dotenv
from pathlib import Path

# --- CONFIG ---
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
load_dotenv(Path(__file__).with_name(".env"))
from database.upgrade import database_path, ensure_columns
from lead_signals import category_medians, save_signals

DB_PATH = database_path()

# Categories FORCRUX does NOT want (bunk shops, tiny stalls, low-ticket local shops)
BLOCKED_KEYWORDS = {
    "bunk shop", "tea stall", "tea shop", "petti kadai", "pan shop",
    "xerox", "photocopy", "tailor", "puncture", "mechanic",
    "vegetable", "fruit stall", "ration shop", "medical shop",
    "grocery", "kirana", "provisional", "cycle repair", "cobbler",
    "scrap", "welding", "barber", "laundry", "ironing"
}

# Minimum commercial signal to bother running AI/RAG
MIN_REVIEWS = 15
MIN_RATING = 3.8


def is_forcrux_relevant(
    category: str,
    source_category: str,
    business_type: str,
    name: str,
    website: str,
    instagram: str,
    facebook: str,
    linkedin: str,
    reviews: int,
    rating: float,
) -> bool:
    text = f"{category or ''} {source_category or ''} {business_type or ''} {name or ''}".lower()
    if any(kw in text for kw in BLOCKED_KEYWORDS):
        return False

    has_digital_presence = any(
        bool(val and str(val).strip()) for val in (website, instagram, facebook, linkedin)
    )
    strong_footfall = (reviews or 0) >= MIN_REVIEWS and (rating or 0.0) >= MIN_RATING

    return has_digital_presence or strong_footfall


def run_prefilter(conn: sqlite3.Connection) -> dict[str, int]:
    ensure_columns(conn)
    medians = category_medians(conn)
    cursor = conn.execute("SELECT * FROM businesses WHERE agent_status IS NULL OR agent_status='PENDING'")
    columns = [c[0] for c in cursor.description]
    kept = skipped = 0
    for data in cursor.fetchall():
        row = dict(zip(columns, data))
        keep = row["source"] == "WEBSITE_FORM" or is_forcrux_relevant(
            row["category"], row["source_category"], row["business_type"], row["name"],
            row["website"], row["instagram"], row["facebook"], row["linkedin"] or row["youtube"]
            or row["twitter"], row["reviews"], row["rating"])
        if keep:
            save_signals(conn, row, medians.get((row["category"] or "").strip().lower()))
            kept += 1
        else:
            skipped += 1
        conn.execute("UPDATE businesses SET agent_status=? WHERE id=?",
                     ("PENDING" if keep else "SKIPPED", row["id"]))
    return {"kept_pending": kept, "skipped": skipped, "total_checked": kept + skipped}


if __name__ == "__main__":
    with sqlite3.connect(DB_PATH, timeout=30) as connection:
        print(run_prefilter(connection))
