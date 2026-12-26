# 🚀 Google-Maps-Lead-Generator v2.0.0 Enterprise Lead Platform

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue.svg)](https://www.python.org/)
[![Playwright](https://img.shields.io/badge/Playwright-v1.40%2B-green.svg)](https://playwright.dev/python/)
[![FastAPI](https://img.shields.io/badge/FastAPI-Microservice-009688.svg)](https://fastapi.tiangolo.com/)
[![LangGraph](https://img.shields.io/badge/LangGraph-Agentic%20RAG-orange.svg)](https://langchain-ai.github.io/langgraph/)
[![SQLite](https://img.shields.io/badge/Database-SQLite%203-003B57.svg)](https://www.sqlite.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Release: v2.0.0](https://img.shields.io/badge/Release-v2.0.0-brightgreen.svg)](https://github.com/DEEPAKRV07/Google-Maps-Lead-Generator/releases/tag/v2.0.0)

**Google-Maps-Lead-Generator** is a production-grade, enterprise-scale business lead generation, prioritization, and autonomous AI qualification platform. Built on **Playwright**, **SQLite Master DB**, multithreaded contact crawlers, and a decoupled **FastAPI + LangGraph + Qdrant RAG + n8n** agent microservice, it harvests Google Maps businesses, filters low-signal leads deterministically, scores high-value prospects with Gemini, and dispatches live **Telegram** outreach alerts automatically.

---

## 🌟 Key Platform Features

### Scraper & Enrichment Engine (v2.0.0 Core)
- **Single-Command Automated Pipeline**: Running `python lead_generator.py` executes scraping, database persistence, website contact extraction, prioritization, dashboards, CRM exports, and AI analysis automatically in a single command.
- **SQLite Master Source of Truth (`database/db.sqlite3`)**: Zero-RAM relational database storing raw/processed leads, queue states, session audits, and business history trends.
- **Granular Item-Level Resume**: Resumes interruptions at the exact business item index (`Category → Location → Business Index → Item State`).
- **Multithreaded Website Enrichment (`website_crawler.py`)**: `ThreadPoolExecutor(max_workers=4)` worker queue achieves **2.51× faster** website contact crawling without risking Google Maps rate-limits.
- **Standalone HTML & Excel Dashboards (`outputs/dashboard.html`)**: Modern dark-mode web dashboard opening natively in any browser without needing Microsoft Excel.
- **Multi-CRM Exporters (`crm_exporter.py`)**: Automatic formatting for **HubSpot** (`hubspot_import.csv`), **Zoho CRM** (`zoho_import.csv`), and **Salesforce** (`salesforce_import.csv`).
- **FORCRUX AI Website Need & Pitch Analysis (`ai_analyzer.py`)**: Computes explainable confidence scores, digital gap reasons (missing SSL, outdated UI, no social media), and pitch recommendations in `outputs/ai_lead_pitches.xlsx`.
- **Adaptive Delays & Anti-Detection Fingerprinting (`antidetect.py`)**: User-Agent rotation, viewport randomization, smooth human scroll simulation, and latency-based dynamic pacing.
- **Optional Proxy Manager (`proxy_manager.py`)**: Proxy pool rotation with health checks and cooldowns (`PROXY_ENABLED = False` default).

### Agentic Qualification & Outreach Microservice (`agent_service/`)
- **Deterministic Pre-Filter (`migrate_and_filter.py`)**: Filters out low-signal categories (e.g., Bunk Shops) in SQLite before calling any LLM, protecting API quotas.
- **Decoupled FastAPI Service (`main.py`)**: Exposes `GET /health`, `GET /leads/pending`, and `POST /analyze-lead` with strict Pydantic structured outputs.
- **LangGraph State Machine (`graph.py`)**: Multi-step agent workflow (`researcher → scorer → writer`) powered by **Gemini 3.5-flash-lite** that assigns a `1–10` fit score, matches FORCRUX services, and drafts personalized **WhatsApp hooks** and **Email outreach**.
- **Local RAG Memory (`rag_pipeline.py`)**: Scrapes and chunks lead websites into **Qdrant** using local **Ollama** embeddings (`nomic-embed-text`).
- **Automated n8n Orchestration (`n8n_workflows/forcrux_lead_pipeline.json`)**: Dockerized **Schedule Trigger** pulls `PENDING` leads, splits items, calls FastAPI, evaluates score thresholds, and fires live **Telegram Bot** alerts for high-fit leads.
- **Automated Test Suite (`test_agent.py`)**: `pytest` suite verifying pre-filter rules, API health, and structured LLM output schemas (6/6 passing).

---

## ⚙️ Project Architecture & Pipeline

```text
Google Maps (Single Chromium Harvester)
      │
      ▼
SQLite Master Database (database/db.sqlite3 - Source of Truth)
      │
      ├── Queue Engine (Pending, Queued, Running, Retry, Completed, Failed)
      ├── Item-Level Granular Resume Engine (resume_state Table)
      ├── Processed Master Leads (Businesses & BusinessHistory Tables)
      │
      ├───────────────────────────────┬──────────────────────────────┬────────────────────────────────┐
      │                               │                              │                                │
      ▼                               ▼                              ▼                                ▼
Prioritizer Engine            Dashboard Engine              Export Engine                 agent_service/ (Agentic RAG)
(Scoring & Ranking)        (Excel & HTML Dashboard)     (Full, CRM, AI Pitches)           migrate_and_filter.py
      │                               │                              │                                │
      └───────────────────────────────┴──────────────────────────────┘                                ▼
                                      │                                                    n8n (Schedule Trigger)
                                      ▼                                                               │
                      Outputs Directory (outputs/)                                                    ├──► GET /leads/pending
                      ├── all_leads.xlsx                                                              ├──► Split Out (1 item/lead)
                      ├── all_leads_prioritized.xlsx                                                  ├──► POST /analyze-lead (FastAPI)
                      ├── top_25_leads.xlsx                                                           │        │
                      ├── top_50_leads.xlsx                                                           │        ▼
                      ├── top_100_leads.xlsx                                                          │    LangGraph + Qdrant RAG
                      ├── summary.xlsx                                                                │    + Ollama + Gemini 3.5-flash-lite
                      ├── dashboard.html                                                              │
                      ├── ai_lead_pitches.xlsx                                                        └──► If (should_alert == true)
                      ├── duplicates.xlsx                                                                      │
                      ├── failed_leads.xlsx                                                                    ▼
                      ├── leads.txt                                                                   Telegram Bot Live Alert
                      └── CRM_Exports/ (HubSpot, Zoho, Salesforce)                                    (Score, Services, WA Hook, Email)
```

---

## 📁 Directory Structure

```text
Google-Maps-Lead-Generator/
│
├── lead_generator.py          # Main automated lead generator runner
├── prioritizer.py             # Post-processing prioritization & sales strategy engine
├── validator.py               # Phone/email/URL data validator & normalizer
├── website_crawler.py         # ThreadPoolExecutor multithreaded contact crawler
├── dashboard.py               # Dual HTML & Excel analytics dashboard generator
├── crm_exporter.py            # HubSpot, Zoho, and Salesforce exporter
├── ai_analyzer.py             # FORCRUX AI website need & pitch analyzer
├── antidetect.py              # User-Agent rotation & adaptive pacing engine
├── proxy_manager.py           # Optional proxy pool & health manager
├── logger.py                  # Sub-categorized daily logging framework
├── config.py                  # Central configuration file
├── categories.txt             # Target business categories file
├── locations.txt              # Target geographic locations file
│
├── agent_service/             # Decoupled AI Qualification & Automation Microservice
│   ├── docker-compose.yml     # n8n + Qdrant infrastructure (D:\docker_data\ persistence)
│   ├── main.py                # FastAPI server (/health, /leads/pending, /analyze-lead)
│   ├── graph.py               # LangGraph state machine & Gemini structured outputs
│   ├── rag_pipeline.py        # Website chunking + Ollama embeddings + Qdrant indexing
│   ├── migrate_and_filter.py  # Deterministic SQLite schema migration & pre-filter
│   ├── test_agent.py          # Pytest verification suite (6/6 tests)
│   ├── requirements.txt       # Frozen microservice dependencies
│   ├── .env.example           # Environment variable template (no secrets)
│   └── n8n_workflows/
│       └── forcrux_lead_pipeline.json  # Published n8n workflow (Schedule → FastAPI → Telegram)
│
├── database/                  # Master Relational Storage
│   ├── db.sqlite3             # SQLite master database file
│   ├── schema.sql             # DDL relational schema script
│   ├── migrations/            # Version tracking & schema migration scripts
│   └── backups/               # Rolling database snapshot backups
│
├── providers/                 # Plugin Provider Architecture
│   ├── base_provider.py       # Abstract base provider contract
│   ├── google_maps/           # Google Maps plugin & selector registry
│   └── provider_manager.py    # Plugin registry manager
│
├── logs/                      # Sub-Categorized Daily Logs
│   ├── scraper/               # Google Maps navigation & selector logs
│   ├── website/               # Website contact extraction logs
│   ├── database/              # SQLite queries, transactions, & migrations logs
│   └── errors/                # Critical error tracebacks & exception logs
│
├── cache/                     # Cached raw HTML files
├── screenshots/               # Failure & error validation screenshots
├── outputs/                   # Generated reports (Excel, TXT, HTML, CRM, AI)
└── progress.json              # Emergency disaster recovery JSON backup
```

---

## 📦 Installation & Setup

### 1. Clone Repository
```bash
git clone [https://github.com/DEEPAKRV07/Google-Maps-Lead-Generator.git](https://github.com/DEEPAKRV07/Google-Maps-Lead-Generator.git)
cd Google-Maps-Lead-Generator
```

### 2. Install Scraper Dependencies
```bash
pip install -r requirements.txt
playwright install chromium
```

---

## 🚀 Running the Platform

### A. Lead Generation & Enrichment (`lead_generator.py`)
To execute the full automated scraping and export pipeline, run a single command:

```bash
python lead_generator.py
```

This automatically:
1. Initializes SQLite Master DB (`database/db.sqlite3`) and applies migrations.
2. Restores item-level granular resume state.
3. Harvests Google Maps search feeds while skipping duplicate URLs.
4. Crawls business websites concurrently using 4 worker threads.
5. Normalizes phone numbers, emails, ratings, and URLs.
6. Flushes master records to SQLite database.
7. Calculates priority scores, levels (`A+`, `A`, `B`, `C`, `D`), and sales strategies (`Call Business`, `Email First`, `Visit Website`, etc.).
8. Generates all Excel workbooks, plain text files, standalone HTML dashboards, multi-CRM CSVs, and AI pitch reports.
9. Creates rolling SQLite database snapshots in `database/backups/`.

---

### B. Autonomous Agent Service & Telegram Alerts (`agent_service/`)

1. **Start Docker infrastructure (n8n + Qdrant):**
   ```powershell
   cd agent_service
   docker compose up -d
   ```
   *(Ensure Ollama is running with `nomic-embed-text` pulled locally.)*

2. **Create virtual environment & install dependencies:**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

3. **Configure environment variables:**
   Copy `.env.example` to `.env` and add your `GOOGLE_API_KEY`.

4. **Run the deterministic pre-filter:**
   ```powershell
   python migrate_and_filter.py
   ```

5. **Start the FastAPI microservice:**
   ```powershell
   .\.venv\Scripts\uvicorn.exe main:app --host 0.0.0.0 --port 8000 --reload
   ```

6. **Import & publish the n8n workflow:**
   - Open `http://localhost:5678`
   - Click `•••` → **Import JSON** and select `agent_service/n8n_workflows/forcrux_lead_pipeline.json`
   - Add your Telegram Bot token (from `@BotFather`) and your numeric `Chat ID` inside the **Send a text message** node
   - Toggle **Published / Active** ON

7. **Verify with the test suite:**
   ```powershell
   .\.venv\Scripts\pytest.exe test_agent.py -v
   ```

---

## 🔧 Configuration (`config.py`)

All scraper parameters can be customized in `config.py`:

```python
# WORKER POOL & MULTITHREADING
MAX_WORKERS = min(4, os.cpu_count() or 4) # Dynamic thread pool limit
PROXY_ENABLED = False                    # Set to True to enable proxies from proxies.txt

# TIMED SESSION & CHECKPOINT SETTINGS
RUN_MODE = "timed"                       # Options: "timed" or "continuous"
MAX_RUNTIME_MINUTES = 45                 # Timed session runtime limit (minutes)

# DELAY PACING & SCRAPING
HEADLESS = False                         # Set to True for background execution
RANDOM_DELAY_MIN = 1.0                   # Base minimum delay (seconds)
RANDOM_DELAY_MAX = 2.5                   # Base maximum delay (seconds)
```

---

## 📊 Priority Scoring & Sales Strategy Matrix

Leads are scored dynamically based on contactability and digital authority:

| Lead Category | Point Value | Rationale |
|---|---|---|
| **Valid Email** | +25 pts | High-value direct sales channel |
| **Valid Phone** | +20 pts | Direct phone outreach capability |
| **Valid Website** | +15 pts | Indicates established business entity |
| **WhatsApp Link** | +10 pts | Direct mobile messaging channel |
| **Instagram Profile** | +10 pts | Social engagement presence |
| **Facebook Profile** | +10 pts | Social business presence |
| **LinkedIn Profile** | +10 pts | B2B professional network presence |

### Priority Levels
- **`A+` (Score >= 50)**: Premium sales targets (Dark Green `#1E4620`)
- **`A` (Score 35–49)**: High-priority targets (Soft Green `#C3E6CB`)
- **`B` (Score 20–34)**: Medium-priority targets (Soft Yellow `#FFF3CD`)
- **`C` (Score 10–19)**: Low-priority targets (Soft Orange `#FFE8D6`)
- **`D` (Score < 10)**: Minimal contact targets (Soft Red `#F8D7DA`)

---

## 🎯 Generated Output Files

Running `python lead_generator.py` populates the `outputs/` directory:

| File / Directory | Description |
|---|---|
| **`outputs/all_leads.xlsx`** | Master Excel workbook containing all validated business leads |
| **`outputs/all_leads_prioritized.xlsx`** | Prioritized workbook sorted by Priority Score, Level, and Rank |
| **`outputs/top_25_leads.xlsx`** | Export of Top 25 highest-scoring sales leads |
| **`outputs/top_50_leads.xlsx`** | Export of Top 50 highest-scoring sales leads |
| **`outputs/top_100_leads.xlsx`** | Export of Top 100 highest-scoring sales leads |
| **`outputs/summary.xlsx`** | Performance metrics breakdown + `Priority Analytics` sheet |
| **`outputs/dashboard.html`** | Standalone dark-mode web browser analytics dashboard |
| **`outputs/Dashboard.xlsx`** | Excel dashboard workbook |
| **`outputs/ai_lead_pitches.xlsx`** | FORCRUX AI digital gap analysis & pitch report |
| **`outputs/CRM_Exports/`** | Multi-CRM imports (`hubspot_import.csv`, `zoho_import.csv`, `salesforce_import.csv`) |
| **`outputs/duplicates.xlsx`** | Filtered duplicate records |
| **`outputs/failed_leads.xlsx`** | Failed/unparsed extraction records |
| **`outputs/leads.txt`** | Plain-text reference export |

---

## ❓ Frequently Asked Questions (FAQ)

### Q: How do I add new business categories or search locations?
A: Add category names to `categories.txt` (one per line) and location queries to `locations.txt`.

### Q: Can I safely stop the scraper mid-run?
A: Yes! Press `Ctrl + C` or let the timed runtime finish. The scraper creates a safe checkpoint in SQLite (`database/db.sqlite3`) and resumes at the exact next item on rerun.

### Q: Where is the master database stored?
A: SQLite Master Database is stored at `database/db.sqlite3`. Rolling snapshots are saved under `database/backups/`.

### Q: How do I enable proxy rotation?
A: Add HTTP/HTTPS/SOCKS5 proxy URLs to `proxies.txt` and set `PROXY_ENABLED = True` in `config.py`.

---

## 📄 License & Release Notes

- **Version**: **`v2.0.0` Enterprise Release**
- **Repository**: [https://github.com/DEEPAKRV07/Google-Maps-Lead-Generator](https://github.com/DEEPAKRV07/Google-Maps-Lead-Generator)
- **License**: MIT License