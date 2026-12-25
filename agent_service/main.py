import json
import sqlite3
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from rag_pipeline import index_lead_website
from graph import lead_agent_app

REPO_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = REPO_ROOT / "database" / "db.sqlite3"

app = FastAPI(title="FORCRUX Lead Enrichment Agent", version="1.0.0")


class AnalyzeLeadRequest(BaseModel):
    lead_id: int
    name: str
    category: str = ""
    location: str = ""
    website: Optional[str] = ""
    instagram: Optional[str] = ""
    facebook: Optional[str] = ""
    linkedin: Optional[str] = ""
    rating: float = 0.0
    reviews: int = 0


def update_lead_in_db(lead_id: int, status: str, fit_score: int, service_match: list, report: dict) -> None:
    if not DB_PATH.exists():
        return
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            UPDATE businesses
            SET agent_status = ?, fit_score = ?, service_match = ?, ai_report_json = ?
            WHERE id = ?
            """,
            (status, fit_score, json.dumps(service_match), json.dumps(report), lead_id),
        )
        conn.commit()


@app.get("/health")
def health_check():
    return {"status": "ok", "db_exists": DB_PATH.exists()}

@app.get("/leads/pending")
def get_pending_leads(limit: int = 10):
    if not DB_PATH.exists():
        return {"leads": []}
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT id AS lead_id, name, category, location,
                   website, instagram, facebook, linkedin, rating, reviews
            FROM businesses
            WHERE agent_status = 'PENDING'
            ORDER BY reviews DESC, rating DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return {"leads": [dict(row) for row in rows]}

@app.post("/analyze-lead")
def analyze_lead(req: AnalyzeLeadRequest):
    try:
        # 1. Index website into Qdrant (if present)
        chunks_indexed = 0
        if req.website:
            extra_info = f"Business: {req.name} | Category: {req.category} | Location: {req.location}"
            chunks_indexed = index_lead_website(req.lead_id, req.website, extra_context=extra_info)

        # 2. Run 3-node LangGraph agent (researcher -> scorer -> writer)
        initial_state = {
            "lead_id": req.lead_id,
            "name": req.name,
            "category": req.category,
            "location": req.location,
            "website": req.website or "",
            "instagram": req.instagram or "",
            "facebook": req.facebook or "",
            "linkedin": req.linkedin or "",
            "rating": req.rating,
            "reviews": req.reviews,
            "rag_context": "",
            "score_report": None,
            "outreach_draft": None,
        }
        result = lead_agent_app.invoke(initial_state)

        score_report = result.get("score_report") or {}
        outreach_draft = result.get("outreach_draft")
        fit_score = score_report.get("fit_score", 0)
        service_match = score_report.get("service_match", [])

        full_report = {
            "chunks_indexed": chunks_indexed,
            "score_report": score_report,
            "outreach_draft": outreach_draft,
        }

        # 3. Persist back to SQLite
        update_lead_in_db(req.lead_id, "PROCESSED", fit_score, service_match, full_report)

        return {
            "lead_id": req.lead_id,
            "name": req.name,
            "fit_score": fit_score,
            "service_match": service_match,
            "should_alert": fit_score >= 7,
            "score_report": score_report,
            "outreach_draft": outreach_draft,
        }
    except Exception as exc:
        update_lead_in_db(req.lead_id, "FAILED", 0, [], {"error": str(exc)})
        raise HTTPException(status_code=500, detail=str(exc))