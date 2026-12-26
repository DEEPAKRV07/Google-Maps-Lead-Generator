"""Read a public example plus optional operator-owned YAML. Never interpolate secrets."""
from collections import defaultdict
from copy import deepcopy
from functools import lru_cache
import os
from pathlib import Path
import re
from string import Formatter

import yaml

ROOT = Path(__file__).resolve().parent
EXAMPLE = ROOT / "brand_profile.example.yaml"


def _path(value: str) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else ROOT / path


def profile_path() -> Path:
    override = os.getenv("BRAND_PROFILE_PATH", "").strip()
    if override:
        path = Path(override).expanduser()
        if not path.is_absolute():
            path = (ROOT / "agent_service" / path).resolve()
            if not path.is_file():
                path = ROOT / override
        if not path.is_file():
            raise ValueError("BRAND_PROFILE_PATH must refer to a readable file")
        return path
    local = ROOT / "brand_profile.yaml"
    return local if local.is_file() else EXAMPLE


@lru_cache(maxsize=8)
def _read(path: Path, modified: int) -> dict:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, yaml.YAMLError):
        raise ValueError("Unable to read the brand profile. Check YAML syntax.") from None
    if not isinstance(data, dict):
        raise ValueError("The brand profile must be a mapping")
    return data


def _load(path: Path) -> dict:
    return deepcopy(_read(path, path.stat().st_mtime_ns))


def _text(mapping: dict, key: str, *, empty=False) -> None:
    value = mapping.get(key)
    if not isinstance(value, str) or (not empty and not value.strip()):
        raise ValueError(f"Invalid brand field: {key}")


def _validate(data: dict) -> None:
    for key in ("company_name", "company_summary", "opt_out_line", "rag_knowledge_dir"):
        _text(data, key)
    for key in ("sender_name", "sender_role", "tagline", "website_url"):
        _text(data, key, empty=True)
    for field in ("app_title", "short_name", "accent_color"):
        _text(data["branding"], field)
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", data["branding"]["accent_color"]):
        raise ValueError("Use a six-digit hex accent color")
    for field in ("subject_template", "body_template"):
        _text(data["email_template"], field)
    offers = data["offer_services"]
    if not isinstance(offers, list) or not offers:
        raise ValueError("Provide at least one offer")
    keys = set()
    for item in offers:
        if not isinstance(item, dict):
            raise ValueError("Each offer must be a mapping")
        for key in ("key", "name", "summary", "pitch_angle"):
            _text(item, key)
        if not re.fullmatch(r"[\w-]{1,64}", item["key"]) or item["key"] in keys:
            raise ValueError("Use unique service keys")
        keys.add(item["key"])
        for field in ("ideal_gaps", "keywords"):
            values = item.get(field, [] if field == "keywords" else None)
            if not isinstance(values, list) or not all(isinstance(x, str) and x.strip() for x in values):
                raise ValueError(f"Invalid offer field: {field}")
        if set(item["ideal_gaps"]) - data["gap_rules"].keys():
            raise ValueError("Unknown ideal gap")
    for rule in data["gap_rules"].values():
        _text(rule, "label")
        if (type(rule["enabled"]) is not bool or type(rule["weight"]) is not int
                or not 0 <= rule["weight"] <= 10):
            raise ValueError("Use a boolean enabled flag and an integer weight from 0 to 10")


def load_profile(path: str | Path | None = None) -> dict:
    """Keep the template's defaults for omitted rules. Replace the service list as a unit."""
    selected = _path(str(path)) if path is not None else profile_path()
    data = _load(EXAMPLE)
    if selected != EXAMPLE:
        local = _load(selected)
        for section in ("branding", "email_template", "gap_rules"):
            overrides = local.pop(section, {})
            if not isinstance(overrides, dict):
                raise ValueError(f"Invalid profile section: {section}")
            if section == "gap_rules":
                for name, rule in overrides.items():
                    if name not in data[section] or not isinstance(rule, dict):
                        raise ValueError("Invalid gap rule")
                    data[section][name].update(rule)
            else:
                data[section].update(overrides)
        data.update(local)
    for key in ("company_name", "sender_name", "website_url"):
        override = os.getenv(key.upper(), "").strip()
        if override:
            data[key] = override
    _validate(data)
    return data


def knowledge_dir() -> Path:
    return _path(load_profile()["rag_knowledge_dir"])


def public_brand() -> dict:
    data = load_profile()
    defaults = {"company_name": "Lead Desk", "app_title": "Lead Desk", "short_name": "Leads",
                "tagline": "", "accent_color": "#132c31"}
    public = {}
    private = {v for k, v in os.environ.items() if len(v) >= 6 and k.endswith(
        ("_TOKEN", "_KEY", "_SECRET", "_PASSWORD", "_CHAT_ID"))}
    private.update(v.replace(" ", "") for v in tuple(private) if len(v.replace(" ", "")) >= 6)
    for key, fallback in defaults.items():
        value = (data if key in ("company_name", "tagline") else data["branding"])[key]
        # A misplaced private field should never reach unauthenticated pages.
        unsafe = re.search(r"[@/\\<>\r\n]|(?:\d{6,}|[A-Za-z0-9_-]{28,})|[A-Z_]+(?:TOKEN|PASSWORD|API_KEY)=", value)
        public[key] = fallback if unsafe or len(value) > 160 or any(v in value for v in private) else value
    return public


def render(template: str, values: dict) -> str:
    """Only bare names from the supplied map. No attributes, indexes or format programs."""
    try:
        for _, name, spec, conversion in Formatter().parse(template):
            if name is not None and (not name.isidentifier() or spec or conversion):
                return ""
        return template.format_map(defaultdict(str, {k: str(v or "") for k, v in values.items()}))
    except (ValueError, KeyError, IndexError):
        return ""


def email_copy(lead: dict, signals: dict, profile: dict | None = None) -> dict:
    profile = profile or load_profile()
    values = {k: profile[k] for k in ("company_name", "sender_name", "sender_role", "website_url",
                                      "tagline", "opt_out_line")}
    values.update(business_name=lead.get("name") or "there",
                  city=(lead.get("location") or "").split(",")[0].strip(),
                  gap_summary=signals.get("what_they_lack", ""),
                  recommended_service=signals.get("recommended_service", ""),
                  pitch_statement=signals.get("pitch_statement", ""))
    templates = profile["email_template"]
    subject = render(templates["subject_template"], values) or f"An idea for {values['business_name']}"
    body = render(templates["body_template"], values).strip() or values["pitch_statement"]
    if body and not body.endswith(profile["opt_out_line"]):
        body += "\n\n" + profile["opt_out_line"]
    return {"subject": " ".join(subject.split())[:180], "email_body": body}
