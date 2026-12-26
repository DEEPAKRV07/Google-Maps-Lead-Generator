"""Short SQLite transactions shared by form, team and provider routes."""
import hmac
import json
import os
import sqlite3
from contextlib import closing, contextmanager
from typing import Literal

from fastapi import Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator

from database.upgrade import database_path
from lead_signals import save_signals
from validator import phone_digits


@contextmanager
def connect(*, write: bool = False):
    with closing(sqlite3.connect(database_path(), timeout=30)) as db, db:
        db.row_factory = sqlite3.Row
        db.create_function("phone_digits", 1, phone_digits)
        if write:
            db.execute("BEGIN IMMEDIATE")
        yield db


def require_secret(name: str, value: str) -> None:
    configured = os.getenv(name)
    if not configured:
        raise HTTPException(503, "Integration not configured")
    if not hmac.compare_digest(configured.encode(), value.encode()):
        raise HTTPException(401, "Invalid credentials")


def team(x_team_token: str = Header("")) -> None:
    require_secret("TEAM_ACCESS_TOKEN", x_team_token)


def ingest(x_api_key: str = Header("")) -> None:
    require_secret("INGEST_API_KEY", x_api_key)


class Contact(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(default="", max_length=254, pattern=r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")
    phone: str = Field(default="", max_length=40)
    company: str = Field(default="", max_length=150)
    website: HttpUrl | None = None
    message: str = Field(default="", max_length=4000)
    source: str = Field(default="", max_length=100)
    utm_source: str = Field(default="", max_length=200)
    utm_medium: str = Field(default="", max_length=200)
    utm_campaign: str = Field(default="", max_length=200)
    utm_term: str = Field(default="", max_length=200)
    utm_content: str = Field(default="", max_length=200)

    @field_validator("email")
    @classmethod
    def valid_mailbox(cls, value: str) -> str:
        local, domain = value.split("@")
        if (local.startswith(".") or local.endswith(".") or ".." in value or len(local) > 64
                or any(label.startswith("-") or label.endswith("-") for label in domain.split("."))):
            raise ValueError("Invalid email")
        return value.lower()

    @field_validator("phone")
    @classmethod
    def normalize(cls, value: str) -> str:
        if value and not phone_digits(value):
            raise ValueError("Use international phone format")
        return phone_digits(value)

    @model_validator(mode="after")
    def check_contact(self):
        if not (self.phone or self.email):
            raise ValueError("Include a phone number or email")
        if self.website and (self.website.username or self.website.password):
            raise ValueError("Website must not include credentials")
        return self


class Feedback(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    decision: Literal["APPROVED", "SKIPPED", "CONTACTED", "HANDED_OFF", "CALL_SCHEDULED", "OPTED_OUT"]
    notes: str = Field(default="", max_length=2000)


def add_contact(form: Contact) -> dict:
    email = form.email.lower()
    with connect(write=True) as db:
        found = db.execute("""SELECT id FROM businesses WHERE
            (? <> '' AND lower(email)=?) OR (? <> '' AND phone_digits(phone)=?) LIMIT 1""",
                           (email, email, form.phone, form.phone)).fetchone()
        if found:
            return {"lead_id": found["id"], "duplicate": True}
        tags = {k: v for k, v in form.model_dump().items() if k.startswith("utm_") and v}
        lead_id = db.execute("""INSERT INTO businesses
            (name,contact_name,email,phone,website,message,source,form_source,utm_tags,agent_status,
             rating,reviews,category,location,instagram,facebook,linkedin)
            VALUES (?,?,?,?,?,?,'WEBSITE_FORM',?,?,'PENDING',0,0,'','','','','')""",
            (form.company or form.name, form.name, email, form.phone, str(form.website or ""),
             form.message, form.source, json.dumps(tags))).lastrowid
        row = db.execute("SELECT * FROM businesses WHERE id=?", (lead_id,)).fetchone()
        signals = save_signals(db, dict(row))
        return {"lead_id": lead_id, "duplicate": False, **signals}


def record_feedback(lead_id: int, data: Feedback) -> dict:
    with connect(write=True) as db:
        row = db.execute("SELECT conversation_state FROM businesses WHERE id=?", (lead_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Lead not found")
        state = row[0]
        if state != "CLOSED":
            if data.decision == "CONTACTED" and state == "OUTREACH_PENDING":
                state = "MESSAGE_SENT"
            state = {"SKIPPED": "CLOSED", "OPTED_OUT": "CLOSED", "HANDED_OFF": "NEEDS_HUMAN_HANDOFF",
                     "CALL_SCHEDULED": "CALL_SCHEDULED"}.get(data.decision, state)
        db.execute("""INSERT INTO lead_feedback(lead_id,decision,notes) VALUES(?,?,?)""",
                   (lead_id, data.decision, data.notes))
        db.execute("""UPDATE businesses SET feedback=?, feedback_notes=?, feedback_at=CURRENT_TIMESTAMP,
            updated_at=CURRENT_TIMESTAMP, conversation_state=?,
            email_opt_out=CASE WHEN ?='OPTED_OUT' THEN 1 ELSE email_opt_out END,
            agent_status=CASE WHEN ? IN ('SKIPPED','OPTED_OUT') THEN 'SKIPPED' ELSE agent_status END WHERE id=?""",
            (data.decision, data.notes, state, data.decision, data.decision, lead_id))
        return {"lead_id": lead_id, "decision": data.decision, "conversation_state": state}
