import json
import logging
import re
from html import escape
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional
from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from migrate_and_filter import run_prefilter, ensure_columns
from brand_profile import public_brand
from database.upgrade import database_path
from lead_signals import qualify, category_medians, save_signals
from lead_store import Contact, Feedback, team, ingest, connect, add_contact, record_feedback
from outreach.providers import draft_for, whatsapp_enabled, whatsapp_mode
from outreach import email_sender, sandbox
import scraper_runner
from outreach.handoff import router as whatsapp
from rag_pipeline import index_lead_website
from graph import lead_agent_app

log = logging.getLogger(__name__)
STATIC = Path(__file__).with_name("static")


@asynccontextmanager
async def lifespan(app: FastAPI):
    with connect() as db:
        ensure_columns(db)
    yield


docs_enabled = os.getenv("ENABLE_API_DOCS", "false").strip().lower() == "true"
app = FastAPI(title="Lead Enrichment Agent", version="1.1.0", lifespan=lifespan,
              openapi_url="/openapi.json" if docs_enabled else None,
              docs_url="/docs" if docs_enabled else None,
              redoc_url="/redoc" if docs_enabled else None)


@app.middleware("http")
async def secure_response(request, call_next):
    try:
        response = await call_next(request)
    except Exception as exc:
        log.error("Request failed (%s)", type(exc).__name__)
        response = JSONResponse({"detail": "Service unavailable"}, status_code=500)
    response.headers.update({"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                             "X-Frame-Options": "DENY", "Cache-Control": "no-store"})
    return response


@app.exception_handler(RequestValidationError)
async def invalid_input(request, exc):
    # Default validation errors can include raw form fields, URLs and credential inputs.
    return JSONResponse({"detail": "Invalid request data"}, status_code=422)


@app.get("/brand")
def brand():
    return public_brand()


@app.get("/static/manifest.json")
@app.get("/manifest.json")
def web_manifest():
    meta = public_brand()
    manifest = json.loads((STATIC / "manifest.json").read_text(encoding="utf8"))
    manifest.update(name=meta["app_title"], short_name=meta["short_name"], theme_color=meta["accent_color"])
    return JSONResponse(manifest, media_type="application/manifest+json")


app.include_router(whatsapp)
app.include_router(email_sender.router)
app.include_router(scraper_runner.router)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/app")
def team_login():
    title = escape(public_brand()["app_title"])
    page = (STATIC / "index.html").read_text(encoding="utf8")
    return HTMLResponse(page.replace("<title>Lead Desk</title>", f"<title>{title}</title>"))


@app.get("/n8n", include_in_schema=False)
def automation_editor():
    host = os.getenv("N8N_PUBLIC_HOST")
    if not host or not re.fullmatch(r"[A-Za-z0-9.-]+", host):
        raise HTTPException(404, "Configure the automation hostname first")
    return RedirectResponse(f"https://{host}/")


@app.get("/sw.js")
def service_worker():
    return FileResponse(STATIC / "sw.js", media_type="application/javascript")


@app.post("/leads/filter", dependencies=[Depends(team)])
def filter_leads():
    with connect() as db:
        counts = run_prefilter(db)
        db.execute("""INSERT INTO pipeline_activity(source) VALUES ('filter')
                      ON CONFLICT(source) DO UPDATE SET last_seen=CURRENT_TIMESTAMP""")
    log.info("Lead filter %s", counts)
    return counts


@app.post("/webhooks/contact-form", dependencies=[Depends(ingest)])
def contact_form(payload: Contact):
    return add_contact(payload)


@app.post("/leads/{lead_id}/feedback", dependencies=[Depends(team)])
def feedback(lead_id: int, payload: Feedback):
    return record_feedback(lead_id, payload)


def serialize(row) -> dict:
    lead = dict(row)
    if not lead.get("pitch_statement"):
        computed = qualify(lead)
        for field in ("gap_flags", "what_they_lack", "pitch_statement", "recommended_service"):
            lead[field] = computed[field]
    else:
        lead["gap_flags"] = json.loads(lead.get("gap_flags") or "[]")
    lead["whatsapp_url"] = draft_for(lead)
    return lead


@app.get("/leads/team", dependencies=[Depends(team)])
def team_leads(limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
    with connect() as db:
        rows = db.execute("""SELECT id AS lead_id,name,source,priority_score,fit_score,phone,whatsapp,
            conversation_state,what_they_lack,pitch_statement,recommended_service,gap_flags,
            feedback,feedback_at,feedback_notes,email,message,website,reviews,rating,contact_name,
            email_sent_at,email_opt_out,outreach_status,
            instagram,facebook,linkedin,twitter,youtube FROM businesses
            WHERE agent_status != 'SKIPPED' AND conversation_state != 'CLOSED'
            ORDER BY conversation_state='NEEDS_HUMAN_HANDOFF' DESC, priority_score DESC, id DESC
            LIMIT ? OFFSET ?""", (limit, offset)).fetchall()
        sender = email_sender.provider()
        return {"leads": [{**serialize(row), "test_blocked": email_sender.blocked_recipient(sender, row["email"] or "")}
                          for row in rows]}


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
    with connect(write=True) as conn:
        conn.execute(
            """
            UPDATE businesses
            SET agent_status = ?, fit_score = ?, service_match = ?, ai_report_json = ?
            WHERE id = ? AND agent_status != 'SKIPPED'
            """,
            (status, fit_score, json.dumps(service_match), json.dumps(report), lead_id),
        )


@app.get("/health")
def health_check():
    return {"status": "ok", "db_exists": database_path().exists(), "test_mode": sandbox.test_mode()}


@app.get("/automation/status", dependencies=[Depends(team)])
def automation_status():
    with connect() as db:
        funnel = db.execute("""SELECT
            count(*) FILTER (WHERE agent_status='PENDING') AS pending,
            count(*) FILTER (WHERE fit_score>=7 AND agent_status!='SKIPPED') AS high_fit,
            count(email_sent_at) AS emailed,
            count(*) FILTER (WHERE conversation_state='NEEDS_HUMAN_HANDOFF') AS needs_handoff
            FROM businesses""").fetchone()
        last = db.execute("""SELECT last_seen, last_seen>=datetime('now','-18 minutes') AS recent,
                            strftime('%Y-%m-%dT%H:%M:%SZ',last_seen,'+15 minutes') AS next_run
                            FROM pipeline_activity WHERE source='filter'""").fetchone()
        sender = email_sender.provider()
        return {"test_mode": sandbox.test_mode(), "email_sandbox_fallback": sandbox.fallback_enabled(),
                "whatsapp_mode": whatsapp_mode(), "funnel": dict(funnel), "email_quota": email_sender.quota(db),
                "email_provider": sender, "auto_email": bool(sender and email_sender.auto_email()),
                "auto_whatsapp": bool(whatsapp_enabled() and os.getenv("WHATSAPP_AUTO_REPLY") == "1"
                                      and os.getenv("WHATSAPP_PHONE_ID") and os.getenv("WHATSAPP_TOKEN")),
                "auto_scrape": scraper_runner.enabled(),
                "telegram": ("ON" if last["recent"] else "OVERDUE") if last else "WAITING",
                "next_run": last["next_run"] if last and last["recent"] else None}


@app.get("/leads/pending", dependencies=[Depends(team)])
def get_pending_leads(limit: int = Query(10, ge=1, le=100)):
    with connect() as db:
        rows = db.execute(
            """SELECT id AS lead_id, name, coalesce(category,'') category, coalesce(location,'') location,
                   website, instagram, facebook, linkedin, coalesce(rating,0) rating, coalesce(reviews,0) reviews,
                   source, gap_flags, what_they_lack, pitch_statement, recommended_service, phone, whatsapp,
                   conversation_state, priority_score, fit_score
            FROM businesses WHERE agent_status = 'PENDING'
            ORDER BY source='WEBSITE_FORM' DESC, reviews DESC, rating DESC LIMIT ?""", (limit,)
        ).fetchall()
    return {"leads": [serialize(row) for row in rows]}


@app.post("/analyze-lead", dependencies=[Depends(team)])
def analyze_lead(req: AnalyzeLeadRequest):
    with connect(write=True) as db:
        stored = db.execute("SELECT * FROM businesses WHERE id=?", (req.lead_id,)).fetchone()
        lead = dict(stored) if stored else req.model_dump()
        if stored and lead["agent_status"] == "SKIPPED":
            raise HTTPException(409, "Lead skipped")
        if stored and lead.get("pitch_statement"):
            signals = {k: lead[k] for k in ("pitch_statement", "what_they_lack", "recommended_service", "fit_score")}
            signals.update(gap_flags=json.loads(lead["gap_flags"]), service_match=json.loads(lead["service_match"]))
        elif stored:
            key = (lead["category"] or "").strip().lower()
            signals = save_signals(db, lead, category_medians(db).get(key))
        else:
            signals = qualify(lead)
    try:
        chunks_indexed = 0
        if (stored and lead["source"] == "GOOGLE_MAPS" and lead["website"] and
                signals["fit_score"] >= 7 and os.getenv("ENABLE_LEAD_RAG") == "1"):
            try:
                chunks_indexed = index_lead_website(req.lead_id, lead["website"])
            except Exception as exc:
                log.warning("Index unavailable (%s)", type(exc).__name__)

        # 2. Run 3-node LangGraph agent (researcher -> scorer -> writer)
        initial_state = {
            "lead_id": req.lead_id,
            **{key: lead.get(key) or "" for key in ("name", "category", "location", "website",
                                                     "instagram", "facebook", "linkedin")},
            "rating": lead.get("rating") or 0,
            "reviews": lead.get("reviews") or 0,
            "signals": signals,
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
            "draft_provider": result.get("draft_provider"),
            "score_report": score_report,
            "outreach_draft": outreach_draft,
        }

        # 3. Persist back to SQLite
        update_lead_in_db(req.lead_id, "PROCESSED", fit_score, service_match, full_report)

        # The existing Telegram node reads whatsapp_hook. Keep the stored AI draft link-free.
        whatsapp_url = draft_for({**lead, **signals})
        if outreach_draft and whatsapp_url:
            outreach_draft = {**outreach_draft, "whatsapp_hook": outreach_draft["whatsapp_hook"] + "\n" + whatsapp_url}
        return {
            "lead_id": req.lead_id,
            **signals,
            "name": lead["name"],
            "whatsapp_url": whatsapp_url,
            "fit_score": fit_score,
            "service_match": service_match,
            "should_alert": fit_score >= 7,
            "auto_email_enabled": bool(email_sender.auto_email() and email_sender.provider()
                                       and lead.get("email") and not lead.get("email_opt_out")),
            "draft_provider": result.get("draft_provider"),
            "score_report": score_report,
            "outreach_draft": outreach_draft,
        }
    except Exception as exc:
        log.error("Analysis failed for lead %s (%s)", req.lead_id, type(exc).__name__)
        update_lead_in_db(req.lead_id, "FAILED", 0, [], {"error": type(exc).__name__})
        raise HTTPException(status_code=500, detail="Analysis failed") from None