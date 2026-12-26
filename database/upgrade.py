"""Idempotent additive migration shared by the CLI and the HTTP service."""
import os
import sqlite3
from pathlib import Path

DEFAULT_DB = Path(__file__).resolve().with_name("db.sqlite3")
SEO_COLUMNS = {
    "has_ssl": "INTEGER", "mobile_viewport": "INTEGER", "page_title": "TEXT",
    "meta_description": "TEXT", "has_h1": "INTEGER", "load_bucket": "TEXT",
    "open_graph": "INTEGER", "structured_data": "INTEGER", "robots_txt": "INTEGER",
    "sitemap_xml": "INTEGER", "booking_cta": "INTEGER", "has_contact_form": "INTEGER",
}
COLUMNS = {
    **SEO_COLUMNS, "youtube": "TEXT", "source": "TEXT DEFAULT 'GOOGLE_MAPS'",
    "agent_status": "TEXT DEFAULT 'PENDING'", "fit_score": "INTEGER",
    "service_match": "TEXT", "ai_report_json": "TEXT",
    "gap_flags": "TEXT DEFAULT '[]'", "what_they_lack": "TEXT",
    "pitch_statement": "TEXT", "recommended_service": "TEXT",
    "conversation_state": "TEXT DEFAULT 'OUTREACH_PENDING'",
    "email_sent_at": "TEXT", "outreach_status": "TEXT", "email_opt_out": "INTEGER DEFAULT 0",
    "contact_name": "TEXT", "message": "TEXT", "form_source": "TEXT", "utm_tags": "TEXT",
    "source_key": "TEXT", "feedback": "TEXT", "feedback_at": "TEXT", "feedback_notes": "TEXT",
}


def database_path() -> Path:
    url = os.getenv("DATABASE_URL", "")
    if not url:
        return DEFAULT_DB
    if not url.startswith("sqlite:///") or not url[10:]:
        raise ValueError("Only file-backed sqlite:/// URLs are supported")
    return Path(url[10:]).resolve()


def ensure_columns(conn: sqlite3.Connection) -> None:
    if not conn.execute("PRAGMA table_info(businesses)").fetchone():
        conn.executescript(DEFAULT_DB.with_name("schema.sql").read_text(encoding="utf8"))
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    existing = {r[1] for r in conn.execute("PRAGMA table_info(businesses)")}
    for name, definition in COLUMNS.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE businesses ADD COLUMN {name} {definition}")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_source_key ON businesses(source_key)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_pending ON businesses(agent_status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_email ON businesses(lower(email))")
    conn.execute("""CREATE TABLE IF NOT EXISTS outreach_events (
        message_id TEXT PRIMARY KEY, lead_id INTEGER NOT NULL REFERENCES businesses(id),
        alert_pending INTEGER DEFAULT 0, created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS email_attempts (
        id INTEGER PRIMARY KEY, lead_id INTEGER NOT NULL, status TEXT NOT NULL,
        provider TEXT, approved_by_team INTEGER NOT NULL, reserved INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    attempt_columns = {r[1] for r in conn.execute("PRAGMA table_info(email_attempts)")}
    for name in ("provider_used", "fallback_reason"):
        if name not in attempt_columns:
            conn.execute(f"ALTER TABLE email_attempts ADD COLUMN {name} TEXT")
    conn.execute("""CREATE TABLE IF NOT EXISTS whatsapp_delivery (
        message_id TEXT PRIMARY KEY, status TEXT NOT NULL, event_time INTEGER NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_quota ON email_attempts(reserved,created_at)")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_email_claim ON email_attempts(lead_id) WHERE reserved=1")
    conn.execute("""CREATE TABLE IF NOT EXISTS scrape_jobs (
        id INTEGER PRIMARY KEY, status TEXT NOT NULL,
        started_at TEXT DEFAULT CURRENT_TIMESTAMP, finished_at TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS pipeline_activity (
        source TEXT PRIMARY KEY, last_seen TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS lead_feedback (
        id INTEGER PRIMARY KEY, lead_id INTEGER NOT NULL REFERENCES businesses(id),
        decision TEXT NOT NULL, notes TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")


if __name__ == "__main__":
    with sqlite3.connect(database_path()) as connection:
        ensure_columns(connection)
