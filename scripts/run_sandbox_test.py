"""Run one synthetic lead through the real API routes in a temporary SQLite database."""
import argparse
import importlib.util
import json
import logging
import os
import secrets
import subprocess
import sys
import tempfile
import time
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from whatsapp_simulator import NUMBER, check, simulate

ROOT = Path(__file__).resolve().parents[1]
SERVICE = ROOT / "agent_service"
INBOX = "http://localhost:8025"


def report(channel, result):
    print(f"{channel:<19} | PASS   | {result}", flush=True)


def mailpit_inbox(api):
    import requests

    with requests.Session() as session:
        session.trust_env = False
        response = session.get(api + "/api/v1/messages", timeout=2, allow_redirects=False)
        check(response.status_code == 200, "Mailpit API response")
        return response.json()["messages"]


def verify_delivery(api, subject, recipient):
    for _ in range(12):
        for item in mailpit_inbox(api):
            if (item["Subject"] == subject and
                    any(to["Address"].lower() == recipient.lower() for to in item["To"])):
                return
        time.sleep(.25)
    raise RuntimeError("No matching Mailpit receipt")


def check_email(client, lead_id, recipient, live):
    from outreach import sandbox
    from lead_store import connect
    import requests

    api = sandbox.local_url(os.environ["MAILPIT_API_URL"], mailpit=True)
    use_mock = False
    if not live:
        try:
            mailpit_inbox(api)
        except requests.ConnectionError:
            use_mock = True
    # A new subject prevents old Mailpit messages from satisfying this run.
    from brand_profile import public_brand
    subject = public_brand()["company_name"] + " sandbox " + secrets.token_hex(6)
    with connect(write=True) as db:
        data = db.execute("SELECT ai_report_json FROM businesses WHERE id=?", (lead_id,)).fetchone()
        analysis = json.loads(data[0])
        analysis["outreach_draft"]["subject"] = subject
        analysis["outreach_draft"]["email_body"] = "[Sandbox test only]\n\n" + analysis["outreach_draft"]["email_body"]
        db.execute("UPDATE businesses SET ai_report_json=? WHERE id=?", (json.dumps(analysis), lead_id))
    with patch("smtplib.SMTP") if use_mock else nullcontext() as smtp:
        if use_mock:
            smtp.return_value.__enter__.return_value.send_message.return_value = {}
        response = client.post("/outreach/send-email", json={"lead_id": lead_id, "approved_by_team": True})
        check(response.status_code == 200, "Email request")
        result = response.json()
        if use_mock:
            smtp.return_value.__enter__.return_value.send_message.assert_called_once()
    status = result["status"]
    if status == "SENT" and live:
        report("Email", "Native " + result["provider_used"] + " accepted")
    elif status == "SENT_SANDBOX_FALLBACK" and live:
        verify_delivery(api, subject, recipient)
        report("Email", "Mailpit fallback verified / " + result["fallback_reason"])
    elif status == "SENT_SANDBOX" and not live:
        if use_mock:
            report("Email", "Mailpit unavailable / SMTP mocked")
        else:
            verify_delivery(api, subject, recipient)
            report("Email", "Mailpit SMTP + REST capture verified")
    else:
        raise RuntimeError("Email did not complete")


def run(client, live, whatsapp_only, recipient):
    import graph
    from brand_profile import public_brand
    company = public_brand()["company_name"]
    from lead_store import connect

    with connect(write=True) as db:
        lead_id = db.execute("""INSERT INTO businesses(name, source, phone, email, category, reviews, rating)
            VALUES (?, 'SANDBOX_TEST', ?, ?, 'Dental Clinic', 142, 4.8)""", (company + " Sandbox Test Business", NUMBER, recipient)).lastrowid
    report("Test business", "Temporary SQLite / SANDBOX_TEST")
    if not whatsapp_only:
        filtered = client.post("/leads/filter")
        check(filtered.status_code == 200 and filtered.json()["kept_pending"] == 1, "Filter")
        lead, = client.get("/leads/pending?limit=10").json()["leads"]
        check(lead["lead_id"] == lead_id and lead["source"] == "SANDBOX_TEST", "Test queue")
        report("Lead filter", "One synthetic lead retained")
        model = Mock()
        call = model.with_structured_output.return_value.invoke
        call.return_value = graph.OutreachDraft(subject=company + " test", email_body=lead["pitch_statement"],
                                                whatsapp_hook="Sandbox WhatsApp test")
        with nullcontext() if live else patch.object(graph, "get_llm", return_value=model):
            result = client.post("/analyze-lead", json=lead).json()
        if not live:
            call.assert_called_once()
        check(result.get("should_alert") and result.get("draft_provider") == "gemini", "Qualification")
        report("Qualification", "Gemini live" if live else "High fit / Gemini mocked")
        check_email(client, lead_id, recipient, live)
    simulate(client, lead_id, report, live=live)


def configure(live, path):
    from dotenv import load_dotenv

    load_dotenv(SERVICE / ".env")
    # Keep both application dotenv loaders from reintroducing live integrations.
    os.environ.update(PYTHON_DOTENV_DISABLED="1", DATABASE_URL="sqlite:///" + str(path),
                      TEAM_ACCESS_TOKEN=secrets.token_hex(32), INGEST_API_KEY=secrets.token_hex(32),
                      AUTO_EMAIL_ENABLED="false", AUTO_SCRAPE_ENABLED="false", ENABLE_LEAD_RAG="0", ENABLE_BRAND_RAG="0",
                      AUTO_WHATSAPP_ENABLED="false", LANGCHAIN_TRACING_V2="false", LANGSMITH_TRACING="false")
    for name in ("WHATSAPP_TOKEN", "WHATSAPP_VERIFY_TOKEN", "WHATSAPP_APP_SECRET", "WHATSAPP_API_BASE_URL"):
        os.environ.pop(name, None)
    # Translate Docker's internal service name when running this CLI on the host.
    if not os.getenv("MAILPIT_SMTP_HOST") or os.environ["MAILPIT_SMTP_HOST"] == "mailpit":
        os.environ["MAILPIT_SMTP_HOST"] = "127.0.0.1"
    api = os.getenv("MAILPIT_API_URL", "").strip().rstrip("/") or "http://mailpit:8025"
    os.environ["MAILPIT_API_URL"] = api.replace("http://mailpit:", "http://127.0.0.1:")
    if not live:
        for key in ("GMAIL_APP_PASSWORD", "GMAIL_USER", "RESEND_API_KEY", "TELEGRAM_BOT_TOKEN",
                    "TELEGRAM_CHAT_ID", "GOOGLE_API_KEY", "EMAIL_FROM"):
            os.environ.pop(key, None)
        os.environ.update(TEST_MODE="true", EMAIL_PROVIDER="mailpit", GEMINI_API_KEY=secrets.token_hex(16),
                          EMAIL_DAILY_LIMIT="25", TEST_EMAIL_ALLOWLIST="")


def live_recipient():
    from outreach import email_sender, sandbox
    from graph import gemini_api_key

    allowed = sandbox.allowlist()
    chat = os.getenv("TELEGRAM_CHAT_ID", "")
    missing = []
    if not sandbox.test_mode():
        missing.append("TEST_MODE=true")
    if len(allowed) != 1 or not email_sender.ADDRESS.fullmatch(next(iter(allowed))):
        missing.append("one personal TEST_EMAIL_ALLOWLIST entry")
    if not chat.isdecimal() or not int(chat) or not os.getenv("TELEGRAM_BOT_TOKEN"):
        missing.append("private TELEGRAM_CHAT_ID and TELEGRAM_BOT_TOKEN")
    if email_sender.provider() not in {"gmail_smtp", "resend"}:
        missing.append("configured Gmail or Resend")
    if not gemini_api_key():
        missing.append("GEMINI_API_KEY or GOOGLE_API_KEY")
    if missing:
        print("Live preflight requires " + ", ".join(missing))
        raise RuntimeError("Live configuration incomplete")
    return next(iter(allowed))


def main(whatsapp_only=False):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    flags = parser.add_mutually_exclusive_group()
    flags.add_argument("--dry-run", action="store_true", help="Local capture only (default)")
    if not whatsapp_only:
        flags.add_argument("--live", action="store_true",
                           help="Authorize Gemini, one allowlisted test email and one private Telegram alert")
    args = parser.parse_args()
    live = getattr(args, "live", False)
    venv = SERVICE / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not importlib.util.find_spec("langgraph") and venv.is_file() and Path(sys.executable) != venv:
        return subprocess.call([str(venv), *sys.argv])
    sys.path[:0] = [str(SERVICE), str(ROOT)]
    logging.disable(logging.CRITICAL)  # Suppress SDK logs, including verification URLs.
    print("Channel             | Result | Verification")
    try:
        with tempfile.TemporaryDirectory(prefix="lead-sandbox-") as folder:
            path = Path(folder) / "sandbox.sqlite3"
            configure(live, path)
            from fastapi.testclient import TestClient
            from main import app
            from database.upgrade import database_path
            check(database_path() == path.resolve(), "Isolated database")
            recipient = live_recipient() if live else "sandbox@example.invalid"
            with TestClient(app, headers={"X-Team-Token": os.environ["TEAM_ACCESS_TOKEN"]}) as client:
                run(client, live, whatsapp_only, recipient)
        report("Cleanup", "Temporary database removed")
        return 0
    except Exception as exc:
        # Never print provider exception bodies, request URLs or personal addresses.
        label = str(exc) if type(exc) is RuntimeError and exc.args and str(exc) in {
            "Live configuration incomplete", "Email did not complete", "No matching Mailpit receipt",
            "Qualification", "Filter", "Handoff halt", "Handoff webhook", "FAQ reply", "Receipt webhook",
            "Challenge response", "HMAC rejection", "Isolated database"} else type(exc).__name__
        print(f"Sandbox             | FAIL   | {label}")
        return 1
    finally:
        if not whatsapp_only:
            print("Mailpit inbox " + INBOX)


if __name__ == "__main__":
    raise SystemExit(main())
