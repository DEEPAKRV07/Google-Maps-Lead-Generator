import pytest
from fastapi.testclient import TestClient

from migrate_and_filter import is_forcrux_relevant
from main import app

client = TestClient(app)


# --- 1. FORCRUX Pre-Filter Tests ---
def test_prefilter_skips_bunk_shop():
    assert is_forcrux_relevant(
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
    assert is_forcrux_relevant(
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
    assert is_forcrux_relevant(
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
    assert is_forcrux_relevant(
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