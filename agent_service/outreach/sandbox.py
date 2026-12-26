"""Fail closed when a mode is omitted or misspelled."""
import os
from urllib.parse import urlsplit


def test_mode() -> bool:
    return os.getenv("TEST_MODE", "").strip().lower() != "false"


def allowlist() -> set[str]:
    return {s.strip().lower() for s in os.getenv("TEST_EMAIL_ALLOWLIST", "").split(",") if s.strip()}


def fallback_enabled() -> bool:
    return test_mode() and os.getenv("EMAIL_SANDBOX_FALLBACK", "true").strip().lower() == "true"


def local_url(value: str, *, mailpit: bool = False) -> str:
    """Accept a local HTTP origin only, without credentials, redirect paths or query strings."""
    parsed = urlsplit(value)
    hosts = {"localhost", "127.0.0.1", "::1"}
    if mailpit:
        hosts.add("mailpit")
    if (parsed.scheme != "http" or parsed.hostname not in hosts or parsed.username is not None
            or parsed.path not in ("", "/") or parsed.query or parsed.fragment or not parsed.port):
        raise ValueError("Sandbox requires a local HTTP origin with an explicit port")
    return f"http://{parsed.netloc}"


def mailpit_smtp() -> tuple[str, int]:
    host = os.getenv("MAILPIT_SMTP_HOST", "mailpit").strip().lower()
    port = int(os.getenv("MAILPIT_SMTP_PORT", "1025"))
    if not test_mode() or host not in {"mailpit", "localhost", "127.0.0.1", "::1"} or not 0 < port < 65536:
        raise ValueError("Invalid Mailpit configuration")
    return host, port
