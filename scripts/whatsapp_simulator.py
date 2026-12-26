"""Exercise the application webhook and provider against a loopback-only Graph API."""
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock, patch

NUMBER = "910000000000"
VERSION = "v23.0"
ACCOUNT = "42420001"
HOOK = "/webhooks/whatsapp"


def check(condition, label):
    if not condition:
        raise RuntimeError(label)


@contextmanager
def graph_server(token):
    captured = []

    class Messages(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if self.path != f"/{VERSION}/{ACCOUNT}/messages":
                return self.send_error(404)
            if not hmac.compare_digest(self.headers.get("Authorization", ""), "Bearer " + token):
                return self.send_error(401)
            try:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if body["messaging_product"] != "whatsapp" or body["to"] != NUMBER:
                    return self.send_error(422)
                if body["type"] == "template":
                    template = body["template"]
                    if (template["name"] != "sandbox_greeting" or template["language"]["code"] != "en"
                            or not isinstance(template["components"], list)):
                        return self.send_error(422)
                elif body["type"] != "text" or not isinstance(body["text"]["body"], str) or not body["text"]["body"]:
                    return self.send_error(422)
            except (KeyError, TypeError, ValueError):
                return self.send_error(400)
            captured.append(body)
            message_id = "wamid.sim_" + secrets.token_hex(8)
            payload = json.dumps({"messaging_product": "whatsapp", "contacts": [{"wa_id": NUMBER}],
                                  "messages": [{"id": message_id}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    with ThreadingHTTPServer(("127.0.0.1", 0), Messages) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", captured
        finally:
            server.shutdown()
            worker.join()


def envelope(**fields):
    value = {"messaging_product": "whatsapp", "metadata": {"phone_number_id": ACCOUNT,
             "display_phone_number": "910000000001"}, **fields}
    return {"object": "whatsapp_business_account",
            "entry": [{"id": "42420000", "changes": [{"field": "messages", "value": value}]}]}


def signed_post(client, data, *, invalid=False):
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf8")
    key = os.environ["WHATSAPP_APP_SECRET"].encode()
    sign = hmac.new(key, body, hashlib.sha256).hexdigest()
    return client.post(HOOK, content=body + (b" " if invalid else b""),
                       headers={"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=" + sign})


def incoming(text, *, scoped=False):
    sender = {"from_user_id": "IN.sim_user_01"} if scoped else {"from": NUMBER}
    contact = {"user_id": "IN.sim_user_01"} if scoped else {"wa_id": NUMBER}
    return envelope(contacts=[{"profile": {"name": "Sandbox"}, **contact}],
                    messages=[{**sender, "id": "wamid.in_" + secrets.token_hex(8),
                               "timestamp": str(int(time.time())), "type": "text", "text": {"body": text}}])


def simulate(client, lead_id, report, *, live=False):
    from lead_store import connect
    from outreach import handoff
    from outreach.providers import WhatsAppCloudProvider

    def state():
        with connect() as db:
            return db.execute("SELECT conversation_state FROM businesses WHERE id=? AND source='SANDBOX_TEST'",
                              (lead_id,)).fetchone()[0]

    observed = []

    def capture(payload):
        check(not observed and not payload["disable_notification"] and "URGENT" in payload["text"]
              and f"#{lead_id}" in payload["text"] and payload["chat_id"] == os.environ["TELEGRAM_CHAT_ID"],
              "Unexpected handoff alert")
        observed.append(payload)

    token = secrets.token_hex(24)
    settings = dict(TEST_MODE="true", WHATSAPP_MODE="simulator", AUTO_WHATSAPP_ENABLED="true",
                    WHATSAPP_AUTO_REPLY="1", WHATSAPP_PHONE_ID=ACCOUNT, WHATSAPP_TOKEN=token,
                    WHATSAPP_GRAPH_VERSION=VERSION, WHATSAPP_APP_SECRET=secrets.token_hex(32),
                    WHATSAPP_VERIFY_TOKEN=secrets.token_hex(24))
    if not live:
        settings["TELEGRAM_CHAT_ID"] = "sandbox"
    match = Mock()
    match.similarity_search_with_score.return_value = [(Mock(page_content="hi"), .99)]
    with graph_server(token) as (origin, captured), patch.dict(
        os.environ, **settings, WHATSAPP_API_BASE_URL=origin
    ), patch.object(handoff, "send_telegram", capture), patch.object(handoff, "get_vector_store", return_value=match):
        params = {"hub.mode": "subscribe", "hub.verify_token": settings["WHATSAPP_VERIFY_TOKEN"],
                  "hub.challenge": secrets.token_hex(8)}
        result = client.get(HOOK, params=params)
        check(result.status_code == 200 and result.text == params["hub.challenge"], "Challenge response")
        params["hub.verify_token"] = "incorrect"
        check(client.get(HOOK, params=params).status_code == 403, "Verification rejection")
        greeting = incoming("hi")
        check(signed_post(client, greeting, invalid=True).status_code == 401 and not captured, "HMAC rejection")
        report("Webhook security", "Challenge 200 / wrong token 403 / bad HMAC 401")

        provider = WhatsAppCloudProvider()
        template_id = provider.send_template("+91 00000 00000", "sandbox_greeting", "en", [])
        check(template_id.startswith("wamid.sim_"), "Template receipt")
        check(signed_post(client, greeting).status_code == 200 and state() == "AI_REPLIED", "FAQ reply")
        check([p["type"] for p in captured] == ["template", "text"], "Graph capture")
        report("WhatsApp Graph", "Local template + FAQ text captured")

        for status in ("sent", "delivered", "read"):
            event = envelope(statuses=[{"id": template_id, "recipient_id": NUMBER, "status": status,
                                        "timestamp": str(int(time.time()))}])
            check(signed_post(client, event).status_code == 200, "Receipt webhook")
            with connect() as db:
                stored = db.execute("SELECT status FROM whatsapp_delivery WHERE message_id=?", (template_id,)).fetchone()
                check(stored and stored[0] == status, "Receipt state")
        check(signed_post(client, incoming("STOP", scoped=True)).status_code == 200, "BSUID webhook")
        with connect() as db:
            row = db.execute("SELECT phone,conversation_state FROM businesses WHERE source_key=?",
                             (f"whatsapp:{ACCOUNT}:IN.sim_user_01",)).fetchone()
            check(row and not row[0] and row[1] == "CLOSED", "Opaque BSUID handling")
        report("WhatsApp events", "sent -> delivered -> read / BSUID accepted")

        question = incoming("Yes, how much does a website cost? Can we schedule a call?")
        for event in (question, question, incoming("hi")):
            check(signed_post(client, event).status_code == 200, "Handoff webhook")
            check(state() == handoff.HANDOFF and len(captured) == 2 and len(observed) == 1, "Handoff halt")
        report("Human handoff", "NEEDS_HUMAN_HANDOFF / replies stopped")

    # Only the CLI's explicit live path can deliver one captured alert to a private test chat.
    if live:
        handoff.send_telegram(observed[0])
    report("Telegram", "Private test alert sent" if live else "One urgent alert mocked")


if __name__ == "__main__":
    from run_sandbox_test import main
    raise SystemExit(main(whatsapp_only=True))
