import os
from typing import List, Literal, Optional, TypedDict
from dotenv import load_dotenv
from pydantic import BaseModel, Field
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.graph import StateGraph, END

from rag_pipeline import retrieve_lead_context

load_dotenv()


# --- 1. STRICT PYDANTIC OUTPUT SCHEMAS ---
class LeadScoreReport(BaseModel):
    fit_score: int = Field(
        ...,
        ge=1,
        le=10,
        description="How strong a fit this business is for FORCRUX services (1=poor, 10=ideal).",
    )
    service_match: List[Literal["web_dev", "social_media", "branding", "seo_growth"]] = Field(
        default_factory=list,
        description="Which FORCRUX services this business clearly needs.",
    )
    pain_points: List[str] = Field(
        default_factory=list,
        description="2-4 concrete digital/branding gaps found in their profile or website.",
    )
    reasoning: str = Field(
        ...,
        description="Short 1-2 sentence explanation for the score.",
    )


class OutreachDraft(BaseModel):
    subject: str = Field(..., description="Short, curiosity-driven email subject line.")
    email_body: str = Field(..., description="Concise, personalized cold outreach email citing exact facts.")
    whatsapp_hook: str = Field(..., description="1-2 line casual WhatsApp/DM opener.")


# --- 2. LANGGRAPH STATE ---
class AgentState(TypedDict):
    lead_id: int
    name: str
    category: str
    location: str
    website: str
    instagram: str
    facebook: str
    linkedin: str
    rating: float
    reviews: int
    rag_context: str
    score_report: Optional[dict]
    outreach_draft: Optional[dict]


def get_llm():
    return ChatGoogleGenerativeAI(
        model="gemini-3.5-flash-lite",
        temperature=0.2,
        google_api_key=os.getenv("GEMINI_API_KEY"),
    )


# --- 3. NODES ---
def researcher_node(state: AgentState) -> dict:
    """Queries Qdrant for this lead's scraped website context and merges social signals."""
    query = (
        f"What does {state['name']} do, what services do they offer, and what "
        "website, branding, or social media gaps are visible?"
    )
    try:
        qdrant_text = retrieve_lead_context(state["lead_id"], query=query, k=4)
    except Exception as exc:
        qdrant_text = f"(No Qdrant context retrieved: {exc})"

    profile_summary = (
        f"Business: {state['name']}\n"
        f"Category: {state['category']}\n"
        f"Location: {state['location']}\n"
        f"Website: {state['website'] or 'MISSING'}\n"
        f"Instagram: {state['instagram'] or 'MISSING'}\n"
        f"Facebook: {state['facebook'] or 'MISSING'}\n"
        f"LinkedIn: {state['linkedin'] or 'MISSING'}\n"
        f"Google Rating: {state['rating']} ({state['reviews']} reviews)\n"
        f"\nScraped Website Context:\n{qdrant_text}"
    )
    return {"rag_context": profile_summary}


def scorer_node(state: AgentState) -> dict:
    """Scores the lead against FORCRUX's service offerings with strict JSON output."""
    llm = get_llm().with_structured_output(LeadScoreReport)

    prompt = f"""You are a B2B lead qualification specialist for FORCRUX, a digital agency offering:
1. Website Development (modern, mobile-responsive sites, portfolios, redesigns)
2. Brand Promotion & Identity
3. Social Media Handling (Instagram/LinkedIn growth & content)

Analyze this business lead and score how suitable they are as a paying client for FORCRUX.
- High score (7-10): Established business with footfall/reviews, clear commercial value, AND obvious gaps (no website, weak social links, outdated positioning).
- Low score (1-6): Tiny/low-ticket local shop, irrelevant business, or already has a world-class website and active social presence.

LEAD DATA:
{state['rag_context']}
"""
    result: LeadScoreReport = llm.invoke(prompt)
    return {"score_report": result.model_dump()}


def writer_node(state: AgentState) -> dict:
    """Drafts a hyper-personalized outreach email & WhatsApp opener citing real gaps."""
    llm = get_llm().with_structured_output(OutreachDraft)
    report = state["score_report"] or {}

    prompt = f"""You are writing outreach for FORCRUX (web development, branding, social media agency).
Write a short, respectful, zero-fluff cold email and a 1-2 line WhatsApp opener to this business.
Reference at least one specific fact from their lead data or pain points.

BUSINESS CONTEXT:
{state['rag_context']}

QUALIFICATION REPORT:
- Fit Score: {report.get('fit_score')}
- Recommended Services: {', '.join(report.get('service_match', []))}
- Pain Points: {'; '.join(report.get('pain_points', []))}
"""
    result: OutreachDraft = llm.invoke(prompt)
    return {"outreach_draft": result.model_dump()}


def should_write_outreach(state: AgentState) -> str:
    """Only draft outreach if fit_score >= 7 to save tokens and keep quality high."""
    score = (state.get("score_report") or {}).get("fit_score", 0)
    if score >= 7:
        return "writer"
    return END


# --- 4. BUILD & COMPILE GRAPH ---
def build_lead_graph():
    workflow = StateGraph(AgentState)

    workflow.add_node("researcher", researcher_node)
    workflow.add_node("scorer", scorer_node)
    workflow.add_node("writer", writer_node)

    workflow.set_entry_point("researcher")
    workflow.add_edge("researcher", "scorer")
    workflow.add_conditional_edges(
        "scorer",
        should_write_outreach,
        {"writer": "writer", END: END},
    )
    workflow.add_edge("writer", END)

    return workflow.compile()


lead_agent_app = build_lead_graph()