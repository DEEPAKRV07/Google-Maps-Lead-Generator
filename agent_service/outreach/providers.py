import os
import re
from abc import ABC, abstractmethod
from urllib.parse import quote

import requests

from validator import phone_digits
from outreach import sandbox


class OutreachProvider(ABC):
    @abstractmethod
    def send(self, phone: str, message: str) -> str:
        """Return a draft URL or the accepted provider message ID."""


class WhatsAppDraftProvider(OutreachProvider):
    def send(self, phone: str, message: str) -> str:
        number = phone_digits(phone)
        return f"https://wa.me/{number}?text={quote(message, safe='')}" if number else ""


def whatsapp_mode() -> str:
    mode = os.getenv("WHATSAPP_MODE", "simulator").strip().lower()
    if mode == "simulator" and sandbox.test_mode():
        return mode
    if mode == "cloud_api" and not sandbox.test_mode():
        return mode
    return "draft"


def whatsapp_enabled() -> bool:
    return (whatsapp_mode() != "draft" and
            os.getenv("AUTO_WHATSAPP_ENABLED", "false").strip().lower() == "true")


class WhatsAppCloudProvider(OutreachProvider):
    def _post(self, phone: str, kind: str, payload: dict) -> str:
        if not whatsapp_enabled():
            raise RuntimeError("WhatsApp Cloud disabled")
        number = phone_digits(phone)
        account = os.getenv("WHATSAPP_PHONE_ID", "")
        token = os.getenv("WHATSAPP_TOKEN")
        version = os.getenv("WHATSAPP_GRAPH_VERSION", "")
        if not number or not token or not account.isdigit() or not re.fullmatch(r"v\d+\.\d+", version):
            raise ValueError("Incomplete WhatsApp Cloud configuration")
        override = os.getenv("WHATSAPP_API_BASE_URL", "").strip().rstrip("/")
        options = {"headers": {"Authorization": f"Bearer {token}"},
                   "json": {"messaging_product": "whatsapp", "to": number, "type": kind, kind: payload},
                   "timeout": 8, "allow_redirects": False}
        path = f"/{version}/{account}/messages"
        if whatsapp_mode() == "simulator":
            origin = sandbox.local_url(override)
            with requests.Session() as client:
                client.trust_env = False
                response = client.post(origin + path, **options)
        else:
            if override and override != "https://graph.facebook.com":
                raise ValueError("Clear the simulator URL before enabling Cloud API")
            response = requests.post("https://graph.facebook.com" + path, **options)
        response.raise_for_status()
        return response.json()["messages"][0]["id"]

    def send(self, phone: str, message: str) -> str:
        return self._post(phone, "text", {"body": message})

    def send_template(self, phone: str, name: str, language: str, components: list[dict]) -> str:
        return self._post(phone, "template", {"name": name, "language": {"code": language},
                                             "components": components})


def draft_for(lead: dict) -> str:
    if lead.get("conversation_state") in ("CLOSED", "CALL_SCHEDULED", "NEEDS_HUMAN_HANDOFF"):
        return ""
    wa = lead.get("whatsapp") or ""
    phone = wa.removeprefix("https://wa.me/").split("?")[0]
    return WhatsAppDraftProvider().send(phone_digits(phone) or lead.get("phone"), lead.get("pitch_statement") or "")
