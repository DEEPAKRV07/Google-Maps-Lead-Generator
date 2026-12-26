"""One stored recipient per request. Reserve a slot before any provider I/O."""
import hashlib
import json
import logging
import os
import re
import smtplib
import sqlite3
import ssl
from email.message import EmailMessage

import requests
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from brand_profile import email_copy, load_profile
from lead_store import connect, team
from outreach import sandbox

log = logging.getLogger(__name__)

router = APIRouter(dependencies=[Depends(team)])
ADDRESS = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")


class SendEmail(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    lead_id: int = Field(gt=0)
    approved_by_team: bool = False
    preview_id: str | None = None


def auto_email() -> bool:
    return os.getenv("AUTO_EMAIL_ENABLED", "false").strip().lower() == "true"


def gmail_app_password() -> str:
    # Google displays app passwords in groups. Never log the configured or compact form.
    raw = os.getenv("GMAIL_APP_PASSWORD", "").strip()
    compact = raw.replace(" ", "")
    return compact if re.fullmatch(r"[A-Za-z0-9]{16}", compact) else raw


def provider() -> str | None:
    choice = os.getenv("EMAIL_PROVIDER", "").strip().lower()
    if choice == "mailpit":
        return choice if sandbox.test_mode() else None
    if choice in ("", "gmail", "gmail_smtp") and ADDRESS.fullmatch(os.getenv("GMAIL_USER", "")):
        if gmail_app_password():
            return "gmail_smtp"
    if choice in ("", "resend") and os.getenv("RESEND_API_KEY", "").strip():
        if ADDRESS.fullmatch(resend_from()):
            return "resend"
    return None


def resend_from() -> str:
    return os.getenv("EMAIL_FROM", "").strip() or ("onboarding@resend.dev" if sandbox.test_mode() else "")


def blocked_recipient(name: str | None, recipient: str) -> bool:
    return (sandbox.test_mode() and name in {"gmail_smtp", "resend"}
            and recipient.strip().lower() not in sandbox.allowlist())


def quota(db: sqlite3.Connection) -> dict:
    try:
        limit = max(0, int(os.getenv("EMAIL_DAILY_LIMIT", "25")))
    except ValueError:
        limit = 0
    used = db.execute("""SELECT count(*) FROM email_attempts
        WHERE reserved=1 AND created_at >= date('now')""").fetchone()[0]
    return {"used": used, "limit": limit}


def draft(row: sqlite3.Row) -> dict:
    profile = load_profile()
    lead = dict(row)
    fallback = email_copy(lead, lead, profile)
    opt_out = profile["opt_out_line"]
    try:
        report = json.loads(row["ai_report_json"] or "{}")
        copy = report.get("outreach_draft") or {}
        subject = str(copy.get("subject") or fallback["subject"])
        body = str(copy.get("email_body") or fallback["email_body"] or "").strip()
    except (ValueError, AttributeError):
        subject, body = "", ""
    subject = " ".join(subject.split())[:180]
    if body and not body.endswith(opt_out):
        body += "\n\n" + opt_out
    message = {"to": (row["email"] or "").strip(), "subject": subject, "body": body}
    return {**message, "preview_id": hashlib.sha256(json.dumps(message).encode()).hexdigest()}


def deliver(name: str, lead_id: int, mail: dict) -> None:
    if blocked_recipient(name, mail["to"]):
        raise ValueError("Recipient outside test allowlist")
    if name in {"gmail_smtp", "mailpit"}:
        local = name == "mailpit"
        sender = "sandbox@example.invalid" if local else os.environ["GMAIL_USER"]
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = sender, mail["to"], mail["subject"]
        msg.set_content(mail["body"])
        address = sandbox.mailpit_smtp() if local else ("smtp.gmail.com", 587)
        with smtplib.SMTP(*address, timeout=15) as smtp:
            if not local:
                smtp.starttls(context=ssl.create_default_context())
                smtp.login(sender, gmail_app_password())
            if smtp.send_message(msg, from_addr=sender, to_addrs=[mail["to"]]):
                raise smtplib.SMTPException("Recipient refused")
    elif name == "resend":
        response = requests.post(
            "https://api.resend.com/emails", timeout=15, allow_redirects=False,
            headers={"Authorization": "Bearer " + os.environ["RESEND_API_KEY"],
                     "Idempotency-Key": f"lead-desk-{lead_id}"},
            json={"from": resend_from(), "to": [mail["to"]],
                  "subject": mail["subject"], "text": mail["body"]})
        response.raise_for_status()
        if not 200 <= response.status_code < 300:
            raise ValueError("Unexpected Resend response")
        if not response.json().get("id"):
            raise ValueError("No delivery receipt")
    else:
        raise ValueError("Unconfigured sender")


def failure_reason(error: Exception) -> str:
    # Never persist an exception string, response body or SMTP server banner.
    if isinstance(error, smtplib.SMTPAuthenticationError):
        return "SMTP authentication rejected"
    if isinstance(error, smtplib.SMTPException):
        return "SMTP delivery failed"
    if isinstance(error, (TimeoutError, requests.Timeout)):
        return "Provider timeout"
    if isinstance(error, requests.HTTPError):
        return "Provider HTTP error"
    if isinstance(error, (OSError, requests.RequestException)):
        return "Provider connection error"
    return "Provider delivery error"


def dispatch(name: str, lead_id: int, mail: dict) -> tuple[str, str, str | None]:
    try:
        deliver(name, lead_id, mail)
    except Exception as exc:
        reason = failure_reason(exc)
        log.warning("Lead %d provider %s failed (%s)", lead_id, name, reason)
        if name in {"gmail_smtp", "resend"} and sandbox.fallback_enabled():
            try:
                deliver("mailpit", lead_id, mail)
            except Exception:
                log.error("Mailpit fallback failed for lead %d", lead_id)
                return "FAILED", "mailpit", reason
            return "SENT_SANDBOX_FALLBACK", "mailpit", reason
        return "FAILED", name, reason
    return ("SENT_SANDBOX" if name == "mailpit" else "SENT"), name, None


@router.get("/outreach/email-preview/{lead_id}")
def preview(lead_id: int):
    with connect() as db:
        row = db.execute("SELECT * FROM businesses WHERE id=?", (lead_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Lead not found")
        return draft(row)


def guard(db: sqlite3.Connection, row: sqlite3.Row, mail: dict, req: SendEmail, name: str | None) -> str:
    if (row["email_opt_out"] or row["agent_status"] == "SKIPPED" or
            row["conversation_state"] == "CLOSED" or db.execute(
                "SELECT 1 FROM businesses WHERE email_opt_out=1 AND lower(trim(email))=lower(?) AND ?<>''",
                (mail["to"], mail["to"])).fetchone()):
        return "BLOCKED_OPT_OUT"
    if row["email_sent_at"] or db.execute("""SELECT 1 FROM email_attempts a
            JOIN businesses b ON b.id=a.lead_id WHERE a.reserved=1 AND
            (a.lead_id=? OR (lower(trim(b.email))=lower(?) AND ?<>''))""",
            (req.lead_id, mail["to"], mail["to"])).fetchone():
        return "BLOCKED_DUPLICATE"
    if row["conversation_state"] != "OUTREACH_PENDING":
        return "BLOCKED_CONVERSATION"
    if blocked_recipient(name, mail["to"]):
        return "BLOCKED_TEST_MODE"
    if not name or not (auto_email() or req.approved_by_team):
        return "DRY_RUN"
    if req.preview_id is not None and req.preview_id != mail["preview_id"]:
        return "BLOCKED_CHANGED_DRAFT"
    if not ADDRESS.fullmatch(mail["to"]) or not mail["body"] or not mail["subject"]:
        return "FAILED"
    usage = quota(db)
    return "BLOCKED_DAILY_CAP" if usage["used"] >= usage["limit"] else "SENDING"


@router.post("/outreach/send-email")
def send_email(req: SendEmail):
    name = provider()
    with connect(write=True) as db:
        row = db.execute("SELECT * FROM businesses WHERE id=?", (req.lead_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Lead not found")
        mail = draft(row)
        status = guard(db, row, mail, req, name)
        attempt = db.execute("""INSERT INTO email_attempts
            (lead_id,status,provider,approved_by_team,reserved) VALUES (?,?,?,?,?)""",
            (req.lead_id, status, name, req.approved_by_team, status == "SENDING")).lastrowid
        if status != "BLOCKED_DUPLICATE":
            db.execute("UPDATE businesses SET outreach_status=? WHERE id=? AND email_sent_at IS NULL",
                       (status, req.lead_id))
    if status != "SENDING":
        return {"lead_id": req.lead_id, "status": status}

    # Retain ambiguous primary attempts against retries. A local capture is not client delivery.
    status, used, reason = dispatch(name, req.lead_id, mail)
    with connect(write=True) as db:
        db.execute("""UPDATE email_attempts SET status=?, provider_used=?, fallback_reason=?, reserved=?
                      WHERE id=?""", (status, used, reason, name != "mailpit", attempt))
        db.execute("""UPDATE businesses SET outreach_status=?,
            email_sent_at=CASE WHEN ?='SENT' THEN CURRENT_TIMESTAMP ELSE email_sent_at END,
            conversation_state=CASE WHEN ?='SENT' AND conversation_state='OUTREACH_PENDING'
                THEN 'MESSAGE_SENT' ELSE conversation_state END, updated_at=CURRENT_TIMESTAMP WHERE id=?""",
            (status, status, status, req.lead_id))
    return {"lead_id": req.lead_id, "status": status, "provider_used": used, "fallback_reason": reason}
