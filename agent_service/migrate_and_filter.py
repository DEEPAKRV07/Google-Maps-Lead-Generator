import sqlite3
from pathlib import Path

# --- CONFIG ---
REPO_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = REPO_ROOT / "database" / "db.sqlite3"  # Confirm with db.py if filename differs
TABLE_NAME = "businesses"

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


def ensure_columns(conn: sqlite3.Connection) -> None:
    cur = conn.cursor()
    existing = {row[1] for row in cur.execute(f"PRAGMA table_info({TABLE_NAME})").fetchall()}

    new_cols = {
        "agent_status": "TEXT DEFAULT 'PENDING'",
        "fit_score": "INTEGER",
        "service_match": "TEXT",
        "ai_report_json": "TEXT",
    }

    for col, col_def in new_cols.items():
        if col not in existing:
            cur.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN {col} {col_def}")
            print(f"[MIGRATE] Added column: {col}")
    conn.commit()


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


def run_prefilter(conn: sqlite3.Connection) -> None:
    cur = conn.cursor()
    rows = cur.execute(
        f"""
        SELECT id, category, source_category, business_type, name,
               website, instagram, facebook, linkedin, reviews, rating
        FROM {TABLE_NAME}
        WHERE agent_status IS NULL OR agent_status = 'PENDING'
        """
    ).fetchall()

    skipped = 0
    kept = 0

    for (
        biz_id, category, source_category, business_type, name,
        website, instagram, facebook, linkedin, reviews, rating
    ) in rows:
        if is_forcrux_relevant(
            category, source_category, business_type, name,
            website, instagram, facebook, linkedin, reviews, rating
        ):
            cur.execute(f"UPDATE {TABLE_NAME} SET agent_status = 'PENDING' WHERE id = ?", (biz_id,))
            kept += 1
        else:
            cur.execute(f"UPDATE {TABLE_NAME} SET agent_status = 'SKIPPED' WHERE id = ?", (biz_id,))
            skipped += 1

    conn.commit()
    print(f"[PRE-FILTER] Kept PENDING: {kept} | Marked SKIPPED: {skipped}")


if __name__ == "__main__":
    if not DB_PATH.exists():
        print(f"[ERROR] Database not found at {DB_PATH}.")
        print("Check the exact DB filename in database/db.py and update DB_PATH.")
    else:
        with sqlite3.connect(DB_PATH) as connection:
            ensure_columns(connection)
            run_prefilter(connection)