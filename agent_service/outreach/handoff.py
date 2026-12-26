"""Signature verification, bounded FAQ retrieval and durable human handoff."""
import hashlib
import hmac
import logging
import os
import re
import time
from typing import TypedDict
from uuid import NAMESPACE_URL, uuid5

import requests
from fastapi import APIRouter, Header, HTTPException, Query, Request
from langgraph.graph import END, StateGraph
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.responses import PlainTextResponse

from brand_profile import load_profile
from lead_store import connect
from outreach.providers import WhatsAppCloudProvider, whatsapp_enabled
from rag_pipeline import get_vector_store

router = APIRouter()
log = logging.getLogger(__name__)
HANDOFF = "NEEDS_HUMAN_HANDOFF"

def approved_faq() -> dict[str, str]:
    profile = load_profile()
    company = profile["company_name"]
    services = ", ".join(item["name"] for item in profile["offer_services"])
    return {
        "hello": f"Hello from {company}! How can our team help?",
        "hi": f"Hi from {company}! How can our team help?",
        "what services do you offer": f"{company} offers {services}.",
        "who are you": f"We are {company}. {profile['company_summary']}",
    }


def seed_faq() -> None:
    """Only questions are indexed. Approved answers always come from the local allowlist."""
    faq = approved_faq()
    get_vector_store().add_texts(
        texts=list(faq), metadatas=[{"kind": "approved_faq"} for _ in faq],
        ids=[str(uuid5(NAMESPACE_URL, "lead-desk:faq:" + question)) for question in faq],
    )


def normalize(text: str) -> str:
    return " ".join(text.casefold().split()).rstrip(".!?")


def classify(text: str, kind: str = "text") -> str:
    question = normalize(text)
    if kind == "text" and re.search(r"\b(stop|unsubscribe|opt out|not interested|do not contact|don't contact)\b", question):
        return "CLOSED"
    # Only exact approved questions can ever reach retrieval. Mixed intent goes to humans.
    return "FAQ" if kind == "text" and question in approved_faq() else HANDOFF


class Reply(TypedDict, total=False):
    question: str
    answer: str


def retrieve_approved(state: Reply) -> Reply:
    from qdrant_client.models import FieldCondition, Filter, MatchValue
    question = state["question"]
    results = get_vector_store().similarity_search_with_score(
        question, k=1, filter=Filter(must=[FieldCondition(
            key="metadata.kind", match=MatchValue(value="approved_faq"))]))
    if results:
        doc, score = results[0]
        faq = approved_faq()
        if score >= 0.90 and doc.page_content == question and question in faq:
            return {"answer": faq[question]}
    return {"answer": ""}


workflow = StateGraph(Reply)
workflow.add_node("approved_faq", retrieve_approved)
workflow.set_entry_point("approved_faq")
workflow.add_edge("approved_faq", END)
faq_graph = workflow.compile()


class Message(BaseModel):
    id: str = Field(min_length=1, max_length=512)
    sender: str | None = Field(default=None, alias="from", pattern=r"^[1-9][0-9]{6,14}$")
    scoped_id: str | None = Field(default=None, alias="from_user_id", min_length=1, max_length=256)
    type: str
    timestamp: int = 0
    text: dict[str, str] | None = None


def send_telegram(payload: dict) -> None:
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    result = requests.post(f"https://api.telegram.org/bot{token}/sendMessage", timeout=6,
                           json=payload, allow_redirects=False)
    result.raise_for_status()
    if not result.json().get("ok"):
        raise ValueError("Telegram rejected alert")


def alert(message_id: str, lead_id: int) -> None:
    try:
        chat = os.environ["TELEGRAM_CHAT_ID"]
        with connect() as db:
            row = db.execute("SELECT name,phone FROM businesses WHERE id=?", (lead_id,)).fetchone()
        send_telegram({"chat_id": chat, "disable_notification": False,
                       "text": f"\U0001f6a8 URGENT \u2022 WhatsApp handoff #{lead_id}\n"
                               f"{row['name']} {row['phone'] or ''}\nAuto-replies paused. Check the team inbox."})
    except Exception:
        log.error("Handoff alert pending for lead %s", lead_id)
        raise HTTPException(503, "Handoff saved. Alert pending.") from None
    with connect(write=True) as db:
        db.execute("UPDATE outreach_events SET alert_pending=0 WHERE message_id=?", (message_id,))


def handle(message: Message) -> None:
    question = normalize((message.text or {}).get("body", ""))
    action = classify(question, message.type)
    with connect(write=True) as db:
        event = db.execute("SELECT * FROM outreach_events WHERE message_id=?", (message.id,)).fetchone()
        if event:
            if not event["alert_pending"]:
                return
            lead_id = event["lead_id"]
            action = HANDOFF
        else:
            # A business-scoped identity is opaque. Never treat its digits as a phone.
            key = None
            if message.sender:
                row = db.execute("""SELECT id,conversation_state FROM businesses
                    WHERE phone_digits(phone)=? OR whatsapp=? ORDER BY id LIMIT 1""",
                    (message.sender, "https://wa.me/" + message.sender)).fetchone()
            else:
                key = f"whatsapp:{os.environ['WHATSAPP_PHONE_ID']}:{message.scoped_id}"
                row = db.execute("SELECT id,conversation_state FROM businesses WHERE source_key=?", (key,)).fetchone()
                if action != "CLOSED":
                    action = HANDOFF
            if not row:
                lead_id = db.execute("""INSERT INTO businesses(name,phone,source_key,source,agent_status)
                    VALUES ('WhatsApp enquiry',?,?,'WHATSAPP','PROCESSED')""", (message.sender or "", key)).lastrowid
                if action != "CLOSED":
                    action = HANDOFF
            else:
                lead_id = row["id"]
                if row["conversation_state"] == "CLOSED":
                    return
                if action != "CLOSED" and row["conversation_state"] in (HANDOFF, "CALL_SCHEDULED"):
                    return
            if action == "FAQ" and (not whatsapp_enabled() or os.getenv("WHATSAPP_AUTO_REPLY") != "1" or
                                    not 0 <= time.time() - message.timestamp < 23 * 3600):
                action = HANDOFF
            db.execute("INSERT INTO outreach_events(message_id,lead_id,alert_pending) VALUES(?,?,?)",
                       (message.id, lead_id, action == HANDOFF))
            if action != "FAQ":
                db.execute("UPDATE businesses SET conversation_state=?, agent_status=CASE WHEN ?='CLOSED' "
                           "THEN 'SKIPPED' ELSE agent_status END WHERE id=?", (action, action, lead_id))
    if action == "FAQ":
        try:
            answer = faq_graph.invoke({"question": question}).get("answer")
        except Exception:
            answer = None
        with connect(write=True) as db:
            current = db.execute("SELECT conversation_state FROM businesses WHERE id=?", (lead_id,)).fetchone()[0]
            if current in (HANDOFF, "CLOSED", "CALL_SCHEDULED"):
                return
            action = HANDOFF
            if answer:
                try:
                    WhatsAppCloudProvider().send(message.sender, answer)
                    action = "AI_REPLIED"
                except Exception:
                    log.warning("FAQ send failed for lead %s", lead_id)
            db.execute("UPDATE businesses SET conversation_state=? WHERE id=?", (action, lead_id))
            db.execute("UPDATE outreach_events SET alert_pending=? WHERE message_id=?",
                       (action == HANDOFF, message.id))
    if action == HANDOFF:
        alert(message.id, lead_id)


@router.get("/webhooks/whatsapp", response_class=PlainTextResponse)
def verify(mode: str = Query(alias="hub.mode"), token: str = Query(alias="hub.verify_token"),
           challenge: str = Query(alias="hub.challenge")):
    if not whatsapp_enabled():
        raise HTTPException(403, "WhatsApp Cloud disabled")
    expected = os.getenv("WHATSAPP_VERIFY_TOKEN")
    if not expected or not hmac.compare_digest(token.encode(), expected.encode()):
        raise HTTPException(403, "Verification failed")
    if mode != "subscribe":
        raise HTTPException(400, "Invalid verification mode")
    return challenge


@router.post("/webhooks/whatsapp")
async def inbound(request: Request, x_hub_signature_256: str = Header("")):
    if not whatsapp_enabled():
        raise HTTPException(403, "WhatsApp Cloud disabled")
    secret = os.getenv("WHATSAPP_APP_SECRET")
    account = os.getenv("WHATSAPP_PHONE_ID")
    if not secret or not account:
        raise HTTPException(503, "WhatsApp not configured")
    expected = "sha256=" + hmac.new(secret.encode(), await request.body(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected.encode(), x_hub_signature_256.encode()):
        raise HTTPException(401, "Invalid signature")
    try:
        data = await request.json()
        if data.get("object", "whatsapp_business_account") != "whatsapp_business_account":
            raise ValueError
        messages, receipts = [], []
        for entry in data["entry"]:
            for change in entry["changes"]:
                value = change["value"]
                if (change.get("field", "messages") != "messages" or
                        value.get("metadata", {}).get("phone_number_id") != account):
                    continue
                contacts = value.get("contacts") or []
                items = value.get("messages", [])
                contact = contacts[0] if len(contacts) == len(items) == 1 else {}
                for item in items:
                    scoped = item.get("from_user_id") or item.get("user_id") or contact.get("user_id")
                    sender = item.get("from") or contact.get("wa_id")
                    if not sender and not scoped:
                        raise ValueError
                    messages.append(Message.model_validate({**item, "from": sender, "from_user_id": scoped}))
                for receipt in value.get("statuses", []):
                    if receipt.get("status") in ("sent", "delivered", "read"):
                        ident = receipt["id"]
                        if not isinstance(ident, str) or not 0 < len(ident) <= 512:
                            raise ValueError
                        receipts.append((ident, receipt["status"], int(receipt["timestamp"])))
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        raise HTTPException(422, "Invalid WhatsApp payload") from None
    if receipts:
        with connect(write=True) as db:
            db.executemany("""INSERT INTO whatsapp_delivery(message_id,status,event_time) VALUES(?,?,?)
                ON CONFLICT(message_id) DO UPDATE SET status=excluded.status,event_time=excluded.event_time
                WHERE whatsapp_delivery.status='sent'
                   OR (whatsapp_delivery.status='delivered' AND excluded.status='read')""", receipts)
    # A failed Telegram delivery must not prevent later messages from pausing automation.
    pending = False
    for message in messages:
        try:
            await run_in_threadpool(handle, message)
        except HTTPException as exc:
            if exc.status_code != 503:
                raise
            pending = True
    if pending:
        raise HTTPException(503, "Handoff saved. Alert pending.")
    return {"received": len(messages)}
