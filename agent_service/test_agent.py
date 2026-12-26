import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from migrate_and_filter import is_relevant
from main import app
from brand_profile import EXAMPLE, load_profile
from outreach import handoff
from outreach.providers import WhatsAppDraftProvider
from lead_signals import qualify


@pytest.fixture(autouse=True)
def offline(tmp_path, monkeypatch):
    global client
    monkeypatch.setenv("BRAND_PROFILE_PATH", str(EXAMPLE))
    for key in ("COMPANY_NAME", "SENDER_NAME", "WEBSITE_URL", "ENABLE_BRAND_RAG"):
        monkeypatch.delenv(key, raising=False)
    path = tmp_path / "test.sqlite3"
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + str(path))
    # Existing provider tests exercise production paths with all transports blocked.
    monkeypatch.setenv("TEST_MODE", "false")
    monkeypatch.setenv("WHATSAPP_MODE", "cloud_api")
    for key in ("TEST_EMAIL_ALLOWLIST", "EMAIL_SANDBOX_FALLBACK", "MAILPIT_SMTP_HOST", "MAILPIT_SMTP_PORT",
                "MAILPIT_API_URL", "WHATSAPP_API_BASE_URL", "WHATSAPP_PHONE_ID", "WHATSAPP_GRAPH_VERSION",
                "WHATSAPP_VERIFY_TOKEN", "GEMINI_API_KEY", "GOOGLE_API_KEY", "ENABLE_LEAD_RAG", "WHATSAPP_AUTO_REPLY",
                "AUTO_WHATSAPP_ENABLED", "AUTO_SCRAPE_ENABLED", "AUTO_EMAIL_ENABLED", "GMAIL_USER",
                "GMAIL_APP_PASSWORD", "EMAIL_PROVIDER", "EMAIL_DAILY_LIMIT", "RESEND_API_KEY", "EMAIL_FROM",
                "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "WHATSAPP_TOKEN", "WHATSAPP_APP_SECRET"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("TEAM_ACCESS_TOKEN", secrets.token_hex())
    monkeypatch.setenv("INGEST_API_KEY", secrets.token_hex())
    monkeypatch.setattr("requests.Session.request", lambda *a, **k: pytest.fail("Unexpected network"))
    monkeypatch.setattr("smtplib.SMTP", lambda *a, **k: pytest.fail("Unexpected SMTP"))
    with TestClient(app, headers={"X-Team-Token": os.environ["TEAM_ACCESS_TOKEN"]}) as client:
        yield path


# --- 1. Lead Pre-Filter Tests ---
def test_prefilter_skips_bunk_shop():
    assert is_relevant(
        category="Bunk Shop",
        source_category="Small Shop",
        business_type="Retail",
        name="Murugan Petti Kadai",
        website="",
        instagram="",
        facebook="",
        linkedin="",
        reviews=40,
        rating=4.5,
    ) is False


def test_prefilter_skips_low_signal_business():
    assert is_relevant(
        category="Bakery",
        source_category="Food",
        business_type="Local",
        name="Corner Bakery",
        website="",
        instagram="",
        facebook="",
        linkedin="",
        reviews=4,
        rating=3.2,
    ) is False


def test_prefilter_keeps_strong_lead_without_website():
    assert is_relevant(
        category="Dental Clinic",
        source_category="Healthcare",
        business_type="Clinic",
        name="SmileCraft Dental Studio",
        website="",
        instagram="",
        facebook="",
        linkedin="",
        reviews=142,
        rating=4.8,
    ) is True


def test_prefilter_keeps_lead_with_website():
    assert is_relevant(
        category="Interior Design",
        source_category="Services",
        business_type="Studio",
        name="Apex Interiors",
        website="https://apexinteriors.in",
        instagram="",
        facebook="",
        linkedin="",
        reviews=5,
        rating=4.0,
    ) is True


# --- 2. FastAPI Endpoint Tests ---
def test_health_endpoint():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_analyze_lead_structured_output():
    payload = {
        "lead_id": 999,
        "name": "SmileCraft Dental Studio",
        "category": "Dental Clinic",
        "location": "Porur, Chennai",
        "website": "",
        "instagram": "",
        "facebook": "",
        "linkedin": "",
        "rating": 4.8,
        "reviews": 142,
    }
    response = client.post("/analyze-lead", json=payload)
    assert response.status_code == 200

    data = response.json()
    assert 1 <= data["fit_score"] <= 10
    assert isinstance(data["service_match"], list)
    assert isinstance(data["should_alert"], bool)
    assert "score_report" in data
    if data["should_alert"]:
        assert data["outreach_draft"] is not None
        assert "subject" in data["outreach_draft"]
        assert "email_body" in data["outreach_draft"]
        assert "whatsapp_hook" in data["outreach_draft"]


def submit(**fields):
    return client.post("/webhooks/contact-form", headers={"X-API-Key": os.environ["INGEST_API_KEY"]},
                       json={"name": "Sample", "email": "sales@example.org", **fields})


def test_webhook_filter_feedback(offline):
    assert client.post("/webhooks/contact-form", json={"name": "X"}).status_code == 401
    assert submit(email="bad").status_code == 422
    assert submit(email="name..bad@example.org").status_code == 422
    assert submit(unexpected=True).status_code == 422
    assert submit(phone="bad").status_code == 422
    form = submit(company="Studio", utm_source="test", phone="+1 (202) 555-0112",
                  website="https://example.org", message="Pricing", source="site").json()
    assert not form["duplicate"]
    assert submit(email="SALES@example.org").json()["duplicate"]
    assert submit(email="another@example.org", phone="12025550112").json()["duplicate"]
    with sqlite3.connect(offline) as db:
        db.execute("INSERT INTO businesses(name) VALUES ('Tea stall')")
        db.execute("INSERT INTO businesses(name,agent_status) VALUES ('Done','PROCESSED')")
    assert client.post("/leads/filter").json() == {"kept_pending": 1, "skipped": 1, "total_checked": 2}
    lead, = client.get("/leads/pending").json()["leads"]
    assert lead["source"] == "WEBSITE_FORM" and lead["gap_flags"] == []
    report = client.post("/analyze-lead", json=lead).json()
    assert report["should_alert"] and report["whatsapp_url"].startswith("https://wa.me/12025550112?")
    assert report["whatsapp_url"] in report["outreach_draft"]["whatsapp_hook"]
    route = f"/leads/{lead['lead_id']}/feedback"
    assert client.post(route, json={"decision": "unknown"}).status_code == 422
    assert client.post(route, headers={"X-Team-Token": "wrong"}, json={"decision": "APPROVED"}).status_code == 401
    for decision, state in [("APPROVED", "OUTREACH_PENDING"), ("CONTACTED", "MESSAGE_SENT"),
                            ("HANDED_OFF", handoff.HANDOFF), ("CALL_SCHEDULED", "CALL_SCHEDULED"),
                            ("SKIPPED", "CLOSED")]:
        assert client.post(route, json={"decision": decision, "notes": "OK"}).json()["conversation_state"] == state
    assert [row["name"] for row in client.get("/leads/team").json()["leads"]] == ["Done"]
    with sqlite3.connect(offline) as db:
        assert db.execute("SELECT count(*) FROM lead_feedback WHERE created_at IS NOT NULL").fetchone()[0] == 5
        assert db.execute("SELECT message,form_source,feedback_notes FROM businesses WHERE id=1").fetchone() == (
            "Pricing", "site", "OK")


def test_team_access(monkeypatch):
    assert client.get("/leads/team", headers={"X-Team-Token": ""}).status_code == 401
    assert client.post("/leads/888/feedback", json={"decision": "SKIPPED"}).status_code == 404
    monkeypatch.delenv("TEAM_ACCESS_TOKEN")
    assert client.get("/leads/team").status_code == 503


def test_pitch_and_draft():
    result = qualify({"name": "Studio", "website": "http://example.org", "has_ssl": 0,
                      "meta_description": "", "page_title": "Studio", "booking_cta": 0})
    assert {"NO_SSL", "MISSING_SEO_META", "NO_WHATSAPP", "NO_BOOKING_CTA"} <= set(result["gap_flags"])
    assert "Studio" in result["pitch_statement"] and load_profile()["company_name"] in result["pitch_statement"]
    assert qualify({"website": "https://example.org"})["gap_flags"] == []
    provider = WhatsAppDraftProvider()
    assert provider.send("+1 202-555-0112", "Hi & /?") == "https://wa.me/12025550112?text=Hi%20%26%20%2F%3F"
    assert not provider.send("", "Hi")


@pytest.mark.parametrize("text", ["yes", "interested", "how much", "share details", "schedule a call",
                                 "discount?", "hi, can you integrate our accounting system?"])
def test_handoff_intent(text):
    assert handoff.classify(text) == "NEEDS_HUMAN_HANDOFF"
    assert handoff.classify("", "audio") == handoff.HANDOFF


def signed_message(text, event_id):
    body = json.dumps({"entry": [{"changes": [{"value": {"metadata": {"phone_number_id": "42"},
        "messages": [{"id": event_id, "from": "12025550112", "type": "text",
                      "timestamp": int(handoff.time.time()), "text": {"body": text}}]}}]}]}).encode()
    digest = hmac.new(os.environ["WHATSAPP_APP_SECRET"].encode(), body, hashlib.sha256).hexdigest()
    return client.post("/webhooks/whatsapp", content=body, headers={"X-Hub-Signature-256": "sha256=" + digest})


def test_signed_handoff_and_replay(monkeypatch):
    submit(phone="+12025550112")
    for key in ("WHATSAPP_APP_SECRET", "TELEGRAM_CHAT_ID", "TELEGRAM_BOT_TOKEN"):
        monkeypatch.setenv(key, secrets.token_hex())
    monkeypatch.setenv("AUTO_WHATSAPP_ENABLED", "true")
    monkeypatch.setenv("WHATSAPP_PHONE_ID", "42")
    monkeypatch.setenv("WHATSAPP_AUTO_REPLY", "1")
    assert client.post("/webhooks/whatsapp", json={}).status_code == 401
    replies, telegram = Mock(), Mock()
    monkeypatch.setattr(handoff.WhatsAppCloudProvider, "send", replies)
    monkeypatch.setattr(handoff.requests, "post", telegram)
    match = Mock(return_value=[(Mock(page_content="hi"), .98)])
    monkeypatch.setattr(handoff, "get_vector_store", lambda: Mock(similarity_search_with_score=match))
    assert signed_message("hi", "a").status_code == 200
    replies.assert_called_once()
    assert client.get("/leads/team").json()["leads"][0]["conversation_state"] == "AI_REPLIED"
    match.return_value = [(Mock(page_content="hi"), .3)]
    telegram.return_value.json.return_value = {"ok": False}
    assert signed_message("hi", "b").status_code == 503
    assert client.get("/leads/team").json()["leads"][0]["conversation_state"] == handoff.HANDOFF
    telegram.return_value.json.return_value = {"ok": True}
    assert signed_message("hi", "b").status_code == 200
    assert signed_message("hi", "b").status_code == 200
    assert signed_message("hi", "c").status_code == 200
    replies.assert_called_once()
    assert telegram.call_count == 2


def test_filter_seo_median_and_optional_polish(offline, monkeypatch):
    with sqlite3.connect(offline) as db:
        db.executemany("""INSERT INTO businesses(name,category,website,page_title,
            meta_description,has_ssl,rating,reviews,instagram)
            VALUES(?,'Studio','http://example.org','Title','',0,4.5,?,'https://instagram.com/studio')""",
                       [("A", 20), ("B", 60)])
    assert client.post("/leads/filter").json()["kept_pending"] == 2
    lead = client.get("/leads/pending").json()["leads"][1]
    assert "LOW_REVIEWS" in lead["gap_flags"]
    assert "LinkedIn" in lead["what_they_lack"]
    monkeypatch.setenv("GEMINI_API_KEY", secrets.token_hex())
    model = Mock()
    monkeypatch.setattr("graph.get_llm", lambda: model)
    invoke = model.with_structured_output.return_value.invoke
    invoke.return_value.model_dump.return_value = {"subject": "Hi", "email_body": "Text", "whatsapp_hook": "Hi"}
    data = client.post("/analyze-lead", json=lead).json()
    assert data["fit_score"] == lead["fit_score"]
    invoke.assert_called_once()
    assert "NO_SSL" in invoke.call_args.args[0]
    assert lead["what_they_lack"] in invoke.call_args.args[0]


def test_no_contact_after_opt_out(monkeypatch):
    submit(phone="+12025550112")
    monkeypatch.setenv("WHATSAPP_APP_SECRET", secrets.token_hex())
    monkeypatch.setenv("AUTO_WHATSAPP_ENABLED", "true")
    monkeypatch.setenv("WHATSAPP_PHONE_ID", "42")
    assert signed_message("stop", "optout").status_code == 200
    assert signed_message("hi", "later").status_code == 200
    assert client.get("/leads/team").json()["leads"] == []
    assert client.get("/leads/pending").json()["leads"] == []


def test_cloud_payloads(monkeypatch):
    from outreach.providers import WhatsAppCloudProvider
    monkeypatch.setenv("AUTO_WHATSAPP_ENABLED", "true")
    monkeypatch.setenv("WHATSAPP_PHONE_ID", "42")
    monkeypatch.setenv("WHATSAPP_TOKEN", secrets.token_hex())
    monkeypatch.setenv("WHATSAPP_GRAPH_VERSION", "v1.0")
    post = Mock()
    post.return_value.json.return_value = {"messages": [{"id": "accepted"}]}
    monkeypatch.setattr("outreach.providers.requests.post", post)
    provider = WhatsAppCloudProvider()
    assert provider.send_template("+12025550112", "hello", "en", []) == "accepted"
    assert post.call_args.kwargs["json"]["template"]["name"] == "hello"
    assert provider.send("+12025550112", "Hi") == "accepted"
    assert post.call_args.kwargs["json"]["type"] == "text"


def test_n8n_pipeline_export():
    raw = (Path(__file__).parent / "n8n_workflows" / "forcrux_lead_pipeline.json").read_text(encoding="utf8")
    workflow = json.loads(raw)
    nodes = {node["name"]: node for node in workflow["nodes"]}
    path = ["Schedule Trigger", "Filter Leads", "Fetch Pending Leads", "Split Out",
            "Analyze Lead", "If", "Send a text message"]
    assert len(nodes) == len(workflow["nodes"]) == len({node["id"] for node in nodes.values()})
    assert not workflow["active"] and not workflow.get("pinData")
    assert nodes[path[0]]["type"] == "n8n-nodes-base.scheduleTrigger"
    assert {name for name, n in nodes.items() if n["type"] != "n8n-nodes-base.stickyNote"} == set(path)
    expected = {a: {"main": [[{"node": b, "type": "main", "index": 0}]]} for a, b in zip(path, path[1:])}
    expected["If"]["main"].append([])
    assert workflow["connections"] == expected

    for name, method, endpoint in [
        ("Filter Leads", "POST", "/leads/filter"),
        ("Fetch Pending Leads", "GET", "/leads/pending?limit=10"),
        ("Analyze Lead", "POST", "/analyze-lead"),
    ]:
        node = nodes[name]
        params = node["parameters"]
        assert node["type"] == "n8n-nodes-base.httpRequest"
        assert (params["method"], params["url"]) == (method, "http://agent_service:8000" + endpoint)
        assert (params["authentication"], params["genericAuthType"]) == ("genericCredentialType", "httpHeaderAuth")
        assert node["credentials"] == {"httpHeaderAuth": {"id": None, "name": "Lead Desk Team (X-Team-Token)"}}
        assert not {"sendHeaders", "headerParameters", "jsonHeaders", "sendQuery"} & params.keys()
    assert nodes["Analyze Lead"]["parameters"]["jsonBody"] == "={{ $json }}"
    assert nodes["Split Out"]["type"] == "n8n-nodes-base.splitOut"
    assert nodes["Split Out"]["parameters"]["fieldToSplitOut"] == "leads"
    assert nodes["If"]["type"] == "n8n-nodes-base.if"
    gate, = nodes["If"]["parameters"]["conditions"]["conditions"]
    assert gate["leftValue"] == "={{ $json.should_alert }}" and gate["rightValue"] is True
    assert gate["operator"] == {"type": "boolean", "operation": "equals"}
    alert = nodes[path[-1]]
    assert alert["type"] == "n8n-nodes-base.telegram"
    assert alert["credentials"] == {"telegramApi": {"id": None, "name": "Lead Desk Telegram"}}
    assert alert["parameters"]["chatId"] == "YOUR_TELEGRAM_CHAT_ID"
    for field in ("fit_score", "service_match", "what_they_lack", "pitch_statement",
                  "whatsapp_hook", "subject", "email_body", "whatsapp_url"):
        assert field in alert["parameters"]["text"]
    assert not re.search(r"(?i)bearer\s+\S+|\d{7,}:[\w-]{30,}|AIza[\w-]{30,}|"
                         r"(?:TEAM_ACCESS_TOKEN|INGEST_API_KEY|TELEGRAM_BOT_TOKEN)\s*=\s*\S+", raw)


def send_request(lead_id, **fields):
    response = client.post("/outreach/send-email", json={"lead_id": lead_id, **fields})
    assert response.status_code == 200
    return response.json()["status"]


@pytest.fixture
def gmail(monkeypatch):
    from unittest.mock import MagicMock
    monkeypatch.setenv("GMAIL_USER", "sender@example.org")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", secrets.token_hex())
    smtp = MagicMock()
    smtp.return_value.__enter__.return_value.send_message.return_value = {}
    monkeypatch.setattr("outreach.email_sender.smtplib.SMTP", smtp)
    return smtp


def test_outreach_auth_and_strict_payload(offline):
    lead = submit().json()["lead_id"]
    bad = {"X-Team-Token": ""}
    url = "/outreach/send-email"
    assert client.post(url, headers=bad, json={"lead_id": lead}).status_code == 401
    assert client.get(f"/outreach/email-preview/{lead}", headers=bad).status_code == 401
    assert client.post(url, json={"lead_id": lead, "approved_by_team": "true"}).status_code == 422
    assert client.post(url, json={"lead_id": lead, "to": "other@example.org"}).status_code == 422
    assert send_request(lead, approved_by_team=True) == "DRY_RUN"
    with sqlite3.connect(offline) as db:
        assert db.execute("SELECT outreach_status,email_sent_at FROM businesses").fetchone() == ("DRY_RUN", None)


def test_gmail_manual_approval_and_duplicate(gmail, offline):
    lead = submit().json()["lead_id"]
    assert send_request(lead) == "DRY_RUN"
    draft = client.get(f"/outreach/email-preview/{lead}").json()
    assert send_request(lead, approved_by_team=True, preview_id="stale") == "BLOCKED_CHANGED_DRAFT"
    gmail.assert_not_called()
    assert send_request(lead, approved_by_team=True, preview_id=draft["preview_id"]) == "SENT"
    assert send_request(lead, approved_by_team=True) == "BLOCKED_DUPLICATE"
    gmail.assert_called_once_with("smtp.gmail.com", 587, timeout=15)
    smtp = gmail.return_value.__enter__.return_value
    assert [call[0] for call in smtp.method_calls] == ["starttls", "login", "send_message"]
    msg, = smtp.send_message.call_args.args
    assert msg["To"] == draft["to"] and msg["Subject"] == draft["subject"]
    assert msg.get_content().strip() == draft["body"]
    assert draft["body"].endswith("Reply STOP / no thanks if not relevant")
    with sqlite3.connect(offline) as db:
        assert db.execute("SELECT outreach_status,email_sent_at IS NOT NULL FROM businesses").fetchone() == ("SENT", 1)
        assert [x[0] for x in db.execute("SELECT status FROM email_attempts ORDER BY id")] == [
            "DRY_RUN", "BLOCKED_CHANGED_DRAFT", "SENT", "BLOCKED_DUPLICATE"]


def test_resend_auto_and_daily_limit(monkeypatch, offline):
    monkeypatch.setenv("RESEND_API_KEY", secrets.token_hex())
    monkeypatch.setenv("EMAIL_FROM", "sender@example.org")
    monkeypatch.setenv("AUTO_EMAIL_ENABLED", "true")
    monkeypatch.setenv("EMAIL_DAILY_LIMIT", "1")
    post = Mock()
    post.return_value.status_code = 200
    post.return_value.json.return_value = {"id": "receipt"}
    monkeypatch.setattr("outreach.email_sender.requests.post", post)
    lead = submit().json()["lead_id"]
    other = submit(email="other@example.org").json()["lead_id"]
    assert send_request(lead) == "SENT"
    assert send_request(other, approved_by_team=True) == "BLOCKED_DAILY_CAP"
    assert client.get("/automation/status").json()["email_quota"] == {"used": 1, "limit": 1}
    post.assert_called_once()
    assert post.call_args.args == ("https://api.resend.com/emails",)
    assert post.call_args.kwargs["headers"]["Idempotency-Key"] == f"lead-desk-{lead}"
    assert post.call_args.kwargs["json"]["to"] == ["sales@example.org"]
    with sqlite3.connect(offline) as db:
        assert db.execute("SELECT status,reserved FROM email_attempts WHERE lead_id=?", (other,)).fetchone() == (
            "BLOCKED_DAILY_CAP", 0)


def test_failed_delivery_remains_reserved(monkeypatch, gmail, offline):
    monkeypatch.setenv("AUTO_EMAIL_ENABLED", "true")
    gmail.return_value.__enter__.return_value.send_message.side_effect = TimeoutError()
    lead = submit().json()["lead_id"]
    assert send_request(lead) == "FAILED"
    assert send_request(lead) == "BLOCKED_DUPLICATE"
    gmail.assert_called_once()
    with sqlite3.connect(offline) as db:
        assert db.execute("SELECT outreach_status,email_sent_at FROM businesses").fetchone() == ("FAILED", None)
        assert db.execute("SELECT sum(reserved) FROM email_attempts").fetchone()[0] == 1


@pytest.mark.parametrize("decision,expected", [("OPTED_OUT", "BLOCKED_OPT_OUT"),
                                                ("HANDED_OFF", "BLOCKED_CONVERSATION")])
def test_email_opt_out_or_handoff(gmail, decision, expected):
    lead = submit().json()["lead_id"]
    assert client.post(f"/leads/{lead}/feedback", json={"decision": decision}).status_code == 200
    assert send_request(lead, approved_by_team=True) == expected
    gmail.assert_not_called()


def test_cloud_default_off():
    from outreach.providers import WhatsAppCloudProvider
    assert client.post("/webhooks/whatsapp", json={}).status_code == 403
    with pytest.raises(RuntimeError, match="disabled"):
        WhatsAppCloudProvider().send("+12025550112", "test")


def test_headless_job_guards_and_lock(offline, monkeypatch):
    import portalocker
    import scraper_runner
    run = Mock(return_value=Mock(returncode=0))
    monkeypatch.setattr(scraper_runner.subprocess, "run", run)
    assert client.post("/scraper/run", headers={"X-Team-Token": ""}).status_code == 401
    assert client.post("/scraper/run").status_code == 403
    monkeypatch.setenv("AUTO_SCRAPE_ENABLED", "true")
    monkeypatch.setattr(scraper_runner, "REPO_ROOT", offline.parent)
    assert client.post("/scraper/run").status_code == 422
    for name in ("categories.txt", "locations.txt"):
        (offline.parent / name).write_text("test", encoding="utf8")
    work = offline.parent / "scraper"
    work.mkdir()
    with portalocker.Lock(work / "scrape.lock", mode="a", timeout=0):
        assert client.post("/scraper/run").status_code == 409
        run.assert_not_called()
    with sqlite3.connect(offline) as db:
        db.execute("INSERT INTO businesses(name) VALUES ('Tea stall')")
    response = client.post("/scraper/run")
    assert response.status_code == 202
    job = "/scraper/jobs/" + str(response.json()["job_id"])
    assert client.get(job, headers={"X-Team-Token": ""}).status_code == 401
    assert client.get(job).json()["status"] == "COMPLETED"
    run.assert_called_once()
    env = run.call_args.kwargs["env"]
    assert env["SCRAPER_HEADLESS"] == "true" and env["DATABASE_URL"].endswith(str(offline))
    assert not {"TEAM_ACCESS_TOKEN", "INGEST_API_KEY", "GMAIL_APP_PASSWORD"} & env.keys()
    with sqlite3.connect(offline) as db:
        assert db.execute("SELECT agent_status FROM businesses").fetchone() == ("SKIPPED",)
    run.side_effect = TimeoutError()
    retry = client.post("/scraper/run").json()
    assert client.get("/scraper/jobs/" + str(retry["job_id"])).json()["status"] == "FAILED"


def test_desk_automation_status(offline):
    assert client.get("/automation/status", headers={"X-Team-Token": ""}).status_code == 401
    status = client.get("/automation/status").json()
    assert not any(status[k] for k in ("auto_email", "auto_whatsapp", "auto_scrape", "email_provider"))
    assert status["email_quota"] == {"used": 0, "limit": 25}
    assert status["next_run"] is None
    submit()
    assert client.post("/leads/filter").status_code == 200
    current = client.get("/automation/status").json()
    assert current["telegram"] == "ON" and current["next_run"].endswith("Z")
    assert current["funnel"]["pending"] == 1 and current["funnel"]["emailed"] == 0
    with sqlite3.connect(offline) as db:
        db.execute("UPDATE pipeline_activity SET last_seen=datetime('now','-20 minutes')")
    assert client.get("/automation/status").json()["telegram"] == "OVERDUE"
    html = client.get("/app").text
    js = client.get("/static/desk.js").text
    for item in ("Team access", "Copy Pitch", "Open WhatsApp (wa.me)", "Send Approved Email", "Free-tier health"):
        assert item in html
    for item in ("/health", "/automation/status", "/outreach/send-email", "approved_by_team: true",
                 "/feedback", "Draft-Only", "Daily Email Quota", "Telegram Alerts", "Auto-WhatsApp"):
        assert item in js


def test_optional_daily_workflow():
    folder = Path(__file__).parent / "n8n_workflows"
    raw = (folder / "optional_auto_outreach_and_scrape.json").read_text(encoding="utf8")
    workflow = json.loads(raw)
    assert not workflow["active"] and not workflow.get("pinData")
    nodes = {n["name"]: n for n in workflow["nodes"]}
    assert len(nodes) == len(workflow["nodes"]) == len({n["id"] for n in nodes.values()})
    assert not re.search(r"(?i)bearer\s+\S+|\d{7,}:[\w-]{30,}|AIza[\w-]{30,}|"
                         r"(?:TEAM_ACCESS_TOKEN|INGEST_API_KEY|TELEGRAM_BOT_TOKEN)\s*=\s*\S+", raw)
    for n in nodes.values():
        if n["type"].endswith(".httpRequest"):
            assert n["credentials"] == {"httpHeaderAuth": {"id": None, "name": "Lead Desk Team (X-Team-Token)"}}
            p = n["parameters"]
            assert p["authentication"] == "genericCredentialType" and p["genericAuthType"] == "httpHeaderAuth"
            assert p["url"].lstrip("=").startswith("http://agent_service:8000/")
            assert not {"sendHeaders", "headerParameters", "jsonHeaders", "sendQuery"} & p.keys()
    telegram = nodes["Send a text message"]
    assert telegram["parameters"]["chatId"] == "YOUR_TELEGRAM_CHAT_ID"
    assert telegram["credentials"] == {"telegramApi": {"id": None, "name": "Lead Desk Telegram"}}
    edges = {(name, i, item["node"]) for name, branches in workflow["connections"].items()
             for i, group in enumerate(branches["main"]) for item in group}
    assert all(a in nodes and b in nodes for a, _, b in edges)
    chain = ["Schedule Trigger", "Check modes", "Scrape enabled?", "Daily Scrape",
             "Wait for scraper", "Scrape status", "Still running?"]
    tail = ["Scrape complete?", "Filter Leads", "Fetch Pending Leads", "Split Out",
            "Analyze Lead", "If", "Auto-email enabled?", "Send Email"]
    assert edges == {(a, 0, b) for seq in (chain, tail) for a, b in zip(seq, seq[1:])} | {
        ("Scrape enabled?", 1, "Filter Leads"), ("Still running?", 0, "Wait for scraper"),
        ("Still running?", 1, "Scrape complete?"), ("If", 0, "Send a text message")}
    for node, flag in [("Scrape enabled?", "auto_scrape"), ("If", "should_alert"),
                       ("Auto-email enabled?", "auto_email_enabled")]:
        gate, = nodes[node]["parameters"]["conditions"]["conditions"]
        assert gate["leftValue"] == "={{ $json." + flag + " }}" and gate["rightValue"] is True
    assert nodes["Daily Scrape"]["parameters"]["url"].endswith("/scraper/run")
    assert nodes["Send Email"]["parameters"]["url"].endswith("/outreach/send-email")
    assert "approved_by_team: false" in nodes["Send Email"]["parameters"]["jsonBody"]


def test_daily_pipeline_with_mocked_scraper_and_delivery(offline, monkeypatch, gmail):
    import scraper_runner
    monkeypatch.setenv("AUTO_SCRAPE_ENABLED", "true")
    monkeypatch.setenv("AUTO_EMAIL_ENABLED", "true")
    monkeypatch.setattr(scraper_runner, "REPO_ROOT", offline.parent)
    for name in ("categories.txt", "locations.txt"):
        (offline.parent / name).write_text("sample", encoding="utf8")

    def collect(*args, **kwargs):
        with sqlite3.connect(offline) as db:
            db.execute("""INSERT INTO businesses(name,category,reviews,rating,email,phone)
                          VALUES ('Demo Studio','Dental Clinic',142,4.8,'demo@example.org','+12025550144')""")
            db.execute("INSERT INTO businesses(name) VALUES ('Tea stall')")
        return Mock(returncode=0)

    monkeypatch.setattr(scraper_runner.subprocess, "run", collect)
    mode = client.get("/automation/status").json()
    assert mode["auto_scrape"] and mode["auto_email"]
    job_id = client.post("/scraper/run").json()["job_id"]
    assert client.get(f"/scraper/jobs/{job_id}").json()["status"] == "COMPLETED"
    assert client.post("/leads/filter").json()["kept_pending"] == 1
    lead, = client.get("/leads/pending?limit=10").json()["leads"]
    analysis = client.post("/analyze-lead", json=lead).json()
    assert analysis["should_alert"] and analysis["auto_email_enabled"]
    assert analysis["whatsapp_url"].startswith("https://wa.me/")
    gmail.assert_not_called()
    assert send_request(analysis["lead_id"], approved_by_team=False) == "SENT"
    gmail.assert_called_once()
    msg, = gmail.return_value.__enter__.return_value.send_message.call_args.args
    assert msg["To"] == "demo@example.org"
    assert msg["Subject"] == analysis["outreach_draft"]["subject"]
    assert analysis["outreach_draft"]["email_body"] in msg.get_content()
    assert client.get("/automation/status").json()["funnel"]["emailed"] == 1
    assert client.get("/leads/pending").json()["leads"] == []


@pytest.mark.parametrize("provider", ["gmail_smtp", "resend"])
def test_sandbox_denies_unlisted_email(offline, monkeypatch, gmail, provider):
    monkeypatch.delenv("TEST_MODE")
    monkeypatch.setenv("EMAIL_PROVIDER", provider)
    monkeypatch.setenv("RESEND_API_KEY", secrets.token_hex())
    monkeypatch.setenv("TEST_EMAIL_ALLOWLIST", "myaddress@example.org,sales@example.org.invalid")
    lead = submit().json()["lead_id"]
    assert send_request(lead, approved_by_team=True) == "BLOCKED_TEST_MODE"
    assert client.get("/leads/team").json()["leads"][0]["test_blocked"]
    gmail.assert_not_called()
    with sqlite3.connect(offline) as db:
        assert db.execute("SELECT status,reserved,provider_used FROM email_attempts").fetchone() == (
            "BLOCKED_TEST_MODE", 0, None)


@pytest.mark.parametrize("mode,fallback,mailpit_ok,expected", [
    ("true", "true", True, "SENT_SANDBOX_FALLBACK"),
    ("false", "true", True, "FAILED"),
    ("true", "false", True, "FAILED"),
    ("true", "true", False, "FAILED"),
])
def test_gmail_auth_failure_policy(offline, monkeypatch, gmail, caplog, mode, fallback, mailpit_ok, expected):
    import smtplib
    from unittest.mock import MagicMock, call

    monkeypatch.setenv("TEST_MODE", mode)
    monkeypatch.setenv("EMAIL_PROVIDER", "gmail_smtp")
    monkeypatch.setenv("EMAIL_SANDBOX_FALLBACK", fallback)
    monkeypatch.setenv("TEST_EMAIL_ALLOWLIST", "other@example.org, Sales@Example.ORG ")
    password = os.environ["GMAIL_APP_PASSWORD"]
    primary = gmail.return_value
    primary.__enter__.return_value.login.side_effect = smtplib.SMTPAuthenticationError(535, password.encode())
    catcher = MagicMock()
    catcher.__enter__.return_value.send_message.return_value = {}
    gmail.side_effect = [primary, catcher if mailpit_ok else TimeoutError(password)]
    lead = submit().json()["lead_id"]
    response = client.post("/outreach/send-email", json={"lead_id": lead, "approved_by_team": True})
    assert response.json()["status"] == expected
    attempted = mode == fallback == "true"
    calls = [call("smtp.gmail.com", 587, timeout=15)]
    if attempted:
        calls.append(call("mailpit", 1025, timeout=15))
    assert gmail.call_args_list == calls
    if expected == "SENT_SANDBOX_FALLBACK":
        local = catcher.__enter__.return_value
        local.login.assert_not_called()
        local.starttls.assert_not_called()
        local.send_message.assert_called_once()
    with sqlite3.connect(offline) as db:
        recorded = db.execute("SELECT provider,provider_used,fallback_reason,status FROM email_attempts").fetchone()
        assert recorded == ("gmail_smtp", "mailpit" if attempted else "gmail_smtp", "SMTP authentication rejected", expected)
        assert db.execute("SELECT email_sent_at,conversation_state FROM businesses").fetchone() == (
            None, "OUTREACH_PENDING")
    assert password not in caplog.text + response.text + repr(recorded)
    assert send_request(lead, approved_by_team=True) == "BLOCKED_DUPLICATE"


def test_resend_sandbox_http_failure(offline, monkeypatch, gmail, caplog):
    import requests
    key = secrets.token_hex()
    monkeypatch.setenv("RESEND_API_KEY", key)
    monkeypatch.setenv("TEST_MODE", "true")
    monkeypatch.setenv("EMAIL_PROVIDER", "resend")
    monkeypatch.setenv("TEST_EMAIL_ALLOWLIST", "sales@example.org")
    post = Mock(side_effect=requests.HTTPError(key))
    monkeypatch.setattr("outreach.email_sender.requests.post", post)
    lead = submit().json()["lead_id"]
    assert send_request(lead, approved_by_team=True) == "SENT_SANDBOX_FALLBACK"
    assert post.call_args.kwargs["json"]["from"] == "onboarding@resend.dev"
    gmail.assert_called_once_with("mailpit", 1025, timeout=15)
    with sqlite3.connect(offline) as db:
        assert db.execute("SELECT provider_used,fallback_reason FROM email_attempts").fetchone() == (
            "mailpit", "Provider HTTP error")
    assert key not in caplog.text


def test_sandbox_native_success(offline, monkeypatch, gmail):
    monkeypatch.setenv("TEST_MODE", "true")
    monkeypatch.setenv("TEST_EMAIL_ALLOWLIST", "sales@example.org")
    assert send_request(submit().json()["lead_id"], approved_by_team=True) == "SENT"
    gmail.assert_called_once_with("smtp.gmail.com", 587, timeout=15)
    with sqlite3.connect(offline) as db:
        assert db.execute("SELECT provider_used,fallback_reason FROM email_attempts").fetchone() == ("gmail_smtp", None)


def test_production_disables_direct_mailpit(monkeypatch, gmail):
    monkeypatch.setenv("EMAIL_PROVIDER", "mailpit")
    assert send_request(submit().json()["lead_id"], approved_by_team=True) == "DRY_RUN"
    gmail.assert_not_called()


def test_gemini_key_priority(monkeypatch):
    import graph
    mock = Mock()
    monkeypatch.setattr(graph, "ChatGoogleGenerativeAI", mock)
    primary, alias = secrets.token_hex(), secrets.token_hex()
    assert not graph.gemini_api_key()
    monkeypatch.setenv("GOOGLE_API_KEY", alias)
    graph.get_llm()
    assert mock.call_args.kwargs["google_api_key"] == alias
    monkeypatch.setenv("GEMINI_API_KEY", primary)
    graph.get_llm()
    assert mock.call_args.kwargs["google_api_key"] == primary


def test_sandbox_dashboard_flags(monkeypatch, gmail):
    monkeypatch.setenv("TEST_MODE", "true")
    monkeypatch.setenv("WHATSAPP_MODE", "simulator")
    assert client.get("/health").json()["test_mode"]
    status = client.get("/automation/status").json()
    assert status["test_mode"] and status["email_sandbox_fallback"]
    assert status["email_provider"] == "gmail_smtp" and status["whatsapp_mode"] == "simulator"
    assert "SANDBOX TEST MODE" in client.get("/app").text
    js = client.get("/static/desk.js").text
    assert "Simulator (No Account)" in js and "Mailpit Fallback" in js


def test_whatsapp_signed_simulator_events(monkeypatch, offline):
    from scripts.whatsapp_simulator import ACCOUNT, HOOK, incoming, signed_post
    for key in ("WHATSAPP_APP_SECRET", "WHATSAPP_VERIFY_TOKEN", "TELEGRAM_CHAT_ID", "TELEGRAM_BOT_TOKEN"):
        monkeypatch.setenv(key, secrets.token_hex())
    monkeypatch.setenv("AUTO_WHATSAPP_ENABLED", "true")
    monkeypatch.setenv("WHATSAPP_MODE", "simulator")
    monkeypatch.setenv("TEST_MODE", "true")
    monkeypatch.setenv("WHATSAPP_PHONE_ID", ACCOUNT)
    params = {"hub.mode": "subscribe", "hub.verify_token": os.environ["WHATSAPP_VERIFY_TOKEN"],
              "hub.challenge": "00123"}
    assert client.get(HOOK, params=params).text == "00123"
    params["hub.verify_token"] = "bad"
    assert client.get(HOOK, params=params).status_code == 403
    telegram, send = Mock(), Mock()
    monkeypatch.setattr(handoff, "send_telegram", telegram)
    monkeypatch.setattr(handoff.WhatsAppCloudProvider, "send", send)
    event = incoming("Yes, how much does a website cost? Can we schedule a call?", scoped=True)
    assert signed_post(client, event, invalid=True).status_code == 401
    telegram.assert_not_called()
    for payload in (event, event, incoming("hi", scoped=True)):
        assert signed_post(client, payload).status_code == 200
    telegram.assert_called_once()
    assert "URGENT" in telegram.call_args.args[0]["text"]
    send.assert_not_called()
    with sqlite3.connect(offline) as db:
        assert db.execute("SELECT conversation_state,phone FROM businesses").fetchall() == [(handoff.HANDOFF, "")]


def test_simulator_cannot_send_to_graph_or_redirect_cloud(monkeypatch):
    from outreach.providers import WhatsAppCloudProvider
    monkeypatch.setenv("AUTO_WHATSAPP_ENABLED", "true")
    monkeypatch.setenv("WHATSAPP_PHONE_ID", "12345")
    monkeypatch.setenv("WHATSAPP_GRAPH_VERSION", "v23.0")
    monkeypatch.setenv("WHATSAPP_TOKEN", secrets.token_hex())
    monkeypatch.setenv("TEST_MODE", "true")
    provider = WhatsAppCloudProvider()
    with pytest.raises(RuntimeError):
        provider.send("+910000000000", "test")
    monkeypatch.setenv("WHATSAPP_MODE", "simulator")
    for url in ("", "https://graph.facebook.com", "http://localhost@external.example:80"):
        monkeypatch.setenv("WHATSAPP_API_BASE_URL", url)
        with pytest.raises(ValueError):
            provider.send("+910000000000", "test")
    monkeypatch.setenv("TEST_MODE", "false")
    monkeypatch.setenv("WHATSAPP_MODE", "cloud_api")
    with pytest.raises(ValueError):
        provider.send("+910000000000", "test")


def test_sandbox_cli_dry_run(offline):
    import socket
    import subprocess
    import sys

    runner = Path(__file__).resolve().parents[1] / "scripts" / "run_sandbox_test.py"
    # Reserve a closed loopback port so the CLI exercises the mock path even on a dev machine.
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        port = str(unused.getsockname()[1])
        env = {**os.environ, "PYTHON_DOTENV_DISABLED": "1", "MAILPIT_API_URL": "http://127.0.0.1:" + port,
               "MAILPIT_SMTP_PORT": port, "MAILPIT_SMTP_HOST": "127.0.0.1"}
        proc = subprocess.run([sys.executable, str(runner), "--dry-run"], env=env, capture_output=True,
                              text=True, timeout=120)
    assert proc.returncode == 0, proc.stdout
    for phrase in ("Gemini mocked", "SMTP mocked", "wrong token 403", "bad HMAC 401", "BSUID accepted",
                   "NEEDS_HUMAN_HANDOFF", "One urgent alert mocked", "Temporary database removed"):
        assert phrase in proc.stdout
    with sqlite3.connect(offline) as db:
        assert db.execute("SELECT count(*) FROM businesses").fetchone()[0] == 0


def test_grouped_gmail_app_password(monkeypatch, gmail):
    compact = secrets.token_hex(8)
    grouped = " ".join(compact[i:i+4] for i in range(0, 16, 4))
    monkeypatch.setenv("GMAIL_APP_PASSWORD", grouped)
    monkeypatch.setenv("TEST_MODE", "true")
    monkeypatch.setenv("TEST_EMAIL_ALLOWLIST", "sales@example.org")
    assert send_request(submit().json()["lead_id"], approved_by_team=True) == "SENT"
    gmail.return_value.__enter__.return_value.login.assert_called_once_with("sender@example.org", compact)
    assert os.environ["GMAIL_APP_PASSWORD"] == grouped


@pytest.fixture
def solar(tmp_path, monkeypatch):
    path = tmp_path / "solar.yaml"
    config = {
        "company_name": "Example Solar",
        "company_summary": "We assess roof space.",
        "sender_name": "Project team",
        "website_url": "https://example.org",
        "tagline": "Cleaner energy",
        "branding": {"app_title": "Solar & Storage", "short_name": "Solar", "accent_color": "#aabbcc"},
        "offer_services": [{"key": "roof", "name": "Roof survey", "summary": "Check suitability.",
                            "ideal_gaps": ["NO_CONTACT_FORM"], "pitch_angle": "schedule a survey",
                            "keywords": ["panels"]}],
        "gap_rules": {"NO_SSL": {"enabled": False},
                      "NO_CONTACT_FORM": {"weight": 3, "label": "No survey form"}},
        "opt_out_line": "Reply stop to opt out.",
        "email_template": {"subject_template": "{business_name} {city} {unknown}",
                           "body_template": "{sender_name} | {company_name} | {website_url}\n"
                                            "{gap_summary} / {recommended_service}\n{opt_out_line}"},
        "rag_knowledge_dir": str(tmp_path / "notes"),
    }
    path.write_text(json.dumps(config), encoding="utf8")
    monkeypatch.setenv("BRAND_PROFILE_PATH", str(path))
    return path


def test_profile_precedence(tmp_path, monkeypatch):
    import brand_profile as brand

    monkeypatch.delenv("BRAND_PROFILE_PATH")
    monkeypatch.setattr(brand, "ROOT", tmp_path)
    assert brand.profile_path() == EXAMPLE
    assert load_profile()["company_name"] == "Acme Growth Studio"
    (tmp_path / "brand_profile.yaml").write_text("company_name: Studio")
    assert load_profile()["company_name"] == "Studio"
    monkeypatch.setenv("BRAND_PROFILE_PATH", str(EXAMPLE))
    assert load_profile()["company_name"] == "Acme Growth Studio"
    for key in ("company_name", "sender_name", "website_url"):
        monkeypatch.setenv(key.upper(), "override")
        assert load_profile()[key] == "override"
    monkeypatch.setenv("BRAND_PROFILE_PATH", str(tmp_path / "absent.yaml"))
    with pytest.raises(ValueError, match="BRAND_PROFILE_PATH"):
        load_profile()


def test_custom_rules_and_inbound_matching(solar):
    lead = {"website": "http://example.org", "has_ssl": 0, "has_contact_form": 0}
    result = qualify(lead)
    assert result["fit_score"] == 6 and result["gap_flags"] == ["NO_CONTACT_FORM"]
    assert "No survey form" in result["what_they_lack"]
    assert "schedule a survey" in result["pitch_statement"]
    assert result["service_match"] == ["roof"]
    assert qualify({**lead, "has_contact_form": None})["fit_score"] == 3
    inbound = qualify({"source": "WEBSITE_FORM", "message": "Tell me about panels."})
    assert inbound["recommended_service"] == "Roof survey"
    assert "Example Solar offers Roof survey" in handoff.approved_faq()["what services do you offer"]


def test_safe_template_and_preview(solar):
    from brand_profile import render
    from outreach.email_sender import draft

    assert render("{company_name.__class__}", {"company_name": "test"}) == ""
    assert render("{sender[0]}", {}) == ""
    assert render("{unclosed", {}) == ""
    lead = {"name": "South\r\nClinic", "location": "City, District", "website": "https://example.org",
            "has_contact_form": 0, "ai_report_json": "{}", "email": "test@example.org"}
    preview = draft({**lead, **qualify(lead)})
    assert preview["subject"] == "South Clinic City"
    assert "Project team | Example Solar | https://example.org" in preview["body"]
    assert "No survey form / Roof survey" in preview["body"]
    assert preview["body"].count("Reply stop to opt out.") == 1


def test_custom_agent_prompt_and_local_fallback(solar, monkeypatch):
    import graph

    lead = {"name": "Demo", "source": "WEBSITE_FORM", "message": "panels"}
    state = {**lead, "signals": qualify(lead), "rag_context": "public details"}
    assert "Roof survey" in graph.writer_node(state)["outreach_draft"]["email_body"]
    monkeypatch.setenv("GEMINI_API_KEY", secrets.token_hex(16))
    llm = Mock()
    monkeypatch.setattr(graph, "get_llm", lambda: llm)
    invoke = llm.with_structured_output.return_value.invoke
    invoke.return_value = graph.OutreachDraft(subject="Review", email_body="Draft", whatsapp_hook="")
    result = graph.writer_node(state)
    prompt = invoke.call_args.args[0]
    assert all(term in prompt for term in ("Example Solar", "We assess roof space.", "Check suitability."))
    assert result["draft_provider"] == "gemini"
    assert result["outreach_draft"]["email_body"].endswith(load_profile()["opt_out_line"])


def test_public_brand_and_manifest(solar, monkeypatch):
    public = client.get("/brand").json()
    assert public == {"company_name": "Example Solar", "app_title": "Solar & Storage",
                      "accent_color": "#aabbcc", "short_name": "Solar", "tagline": "Cleaner energy"}
    assert "<title>Solar &amp; Storage</title>" in client.get("/app").text
    manifest = client.get("/manifest.json").json()
    assert manifest == client.get("/static/manifest.json").json()
    assert manifest["name"] == public["app_title"] and manifest["theme_color"] == "#aabbcc"
    secret = secrets.token_hex(8)
    monkeypatch.setenv("GMAIL_APP_PASSWORD", secret)
    config = json.loads(solar.read_text())
    config.update(company_name="test@example.org", tagline="private " + secret)
    config["branding"]["app_title"] = "/tmp/private"
    solar.write_text(json.dumps(config), encoding="utf8")
    for path in ("/brand", "/app", "/manifest.json"):
        assert all(v not in client.get(path).text for v in (secret, "test@example.org", "/tmp/private"))


def test_security_headers_and_safe_errors(monkeypatch, caplog):
    import main

    sentinel = secrets.token_hex()
    for path in ("/health", "/brand", "/app", "/leads/pending", "/static/desk.js", "/webhooks/whatsapp"):
        response = client.get(path)
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
    assert client.get("/leads/pending", headers={"X-Team-Token": sentinel}).status_code == 401
    for path in ("/outreach/send-email", "/webhooks/contact-form"):
        response = client.post(path, json={"private": sentinel}, headers={"X-API-Key": os.environ["INGEST_API_KEY"]})
        assert response.status_code == 422 and sentinel not in response.text
    monkeypatch.setattr(main, "public_brand", Mock(side_effect=ValueError(sentinel)))
    failure = client.get("/brand")
    assert failure.status_code == 500 and sentinel not in failure.text + caplog.text
    if not main.docs_enabled:
        assert all(client.get(path).status_code == 404 for path in ("/docs", "/redoc", "/openapi.json"))


def test_private_session_and_network_only_worker():
    static = Path(__file__).parent / "static"
    script = (static / "desk.js").read_text(encoding="utf8")
    assert 'token = ""' in script and "clearSession()" in script
    assert '"X-Team-Token": token' in script
    assert not re.search(r"console\.|localStorage|sessionStorage|[?&]token=|\.innerHTML|sourceMappingURL", script)
    assert "cache" not in re.sub(r"//.*", "", (static / "sw.js").read_text(encoding="utf8"))


def test_knowledge_revisions_and_missing_directory(solar, monkeypatch):
    import rag_pipeline as rag

    store = Mock()
    monkeypatch.setattr(rag, "get_vector_store", lambda: store)
    monkeypatch.setattr(rag, "_indexed_revision", None)
    assert rag.retrieve_brand_context("survey") == ""
    folder = Path(load_profile()["rag_knowledge_dir"])
    (folder / "local").mkdir(parents=True)
    for filename in ("README.md", "private.yaml", "blank.txt"):
        (folder / filename).write_text("\n" if filename == "blank.txt" else "ignored")
    assert rag.index_brand_knowledge() is None and not store.add_documents.called
    (folder / "service.md").write_text("A roof survey")
    (folder / "local" / "details.txt").write_text("Reviewed text")
    first = rag.index_brand_knowledge()
    assert first and len(store.add_documents.call_args.kwargs["ids"]) == 2
    store.similarity_search.return_value = [Mock(page_content="Reviewed text")]
    assert rag.retrieve_brand_context("survey") == "Reviewed text"
    assert store.add_documents.call_count == 1
    filters = store.similarity_search.call_args.kwargs["filter"].must
    assert {f.key: f.match.value for f in filters} == {"metadata.kind": "brand", "metadata.revision": first}
    (folder / "service.md").write_text("New version")
    assert rag.index_brand_knowledge() != first and store.add_documents.call_count == 2
