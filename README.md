# Google Maps Lead Generator

Collect public business listings, review evidence for each opportunity and prepare outreach under your own brand. The scraper and the team dashboard use the same [editable profile](brand_profile.example.yaml). Qualification runs locally. Model drafting, scheduled scraping, alerts and delivery are optional.

[Quick start](#quick-start) · [Rebrand](#rebrand-the-desk) · [Collect leads](#collect-leads) · [Connect n8n](#connect-n8n) · [Deployment](DEPLOYMENT.md) · [Masked verification log](docs/proofs/README.md)

## How it works

| Step | Input and result |
| --- | --- |
| Collect | Playwright reads categories and locations. The scraper enriches listings with website observations, stores them in SQLite and writes private reports. Website enquiries can enter through the form webhook. |
| Qualify | The pre-filter checks for commercial activity. `lead_signals.py` matches confirmed gaps to your offers. The team sees the evidence, fit score and suggested pitch. |
| Draft | At **7/10 or higher**, LangGraph prepares copy. Without a Gemini key it uses your YAML templates. A configured model can refine the draft. |
| Review | The mobile desk supports notes, decisions, handoff and opt-out. The standard n8n workflow can alert your team on Telegram. It has no email send node. |
| Deliver | An approved request can send to the stored recipient. The API checks duplicate reservations, opt-outs, conversation state and daily limits. |

**Start with the sandbox.** Leave the email allowlist empty, provider credentials blank, all `AUTO_*` flags off and n8n workflows unpublished. `TEST_MODE=true` limits external email and disables WhatsApp Cloud delivery. It does **not** prevent Gemini calls, n8n Telegram alerts, website visits or a person opening a manual chat link.

## Quick start

Use Git and Docker with the Compose v2 plugin and Linux containers. Windows users can use PowerShell with Docker Desktop. macOS and Linux users can use a POSIX shell. The optional scraper and offline tests use Python 3.11.

Clone your copy, substituting its Git URL. If you already have a checkout, start there.

```sh
git clone YOUR_REPOSITORY_URL Google-Maps-Lead-Generator
cd Google-Maps-Lead-Generator
```

### 1. Create two private files

**Windows PowerShell**

```powershell
if (-not (Test-Path brand_profile.yaml)) { Copy-Item brand_profile.example.yaml brand_profile.yaml }
if (-not (Test-Path agent_service/.env)) { Copy-Item agent_service/.env.example agent_service/.env }
```

**macOS and Linux**

```sh
test -e brand_profile.yaml || cp brand_profile.example.yaml brand_profile.yaml
test -e agent_service/.env || (umask 077 && cp agent_service/.env.example agent_service/.env)
```

Edit `agent_service/.env` privately. Use a password manager to create two distinct random values of at least 32 bytes. Set `TEAM_ACCESS_TOKEN` for the desk and n8n, and `INGEST_API_KEY` for your website backend. Keep the remaining [example settings](agent_service/.env.example) for a first run. The example uses `BRAND_PROFILE_PATH=../brand_profile.yaml`. Both private files are ignored by Git.

**Existing installation?** Preserve your current environment, n8n encryption key, database and volume sources. New local installations use Compose volumes `n8n_data` and `qdrant_data`. For existing host binds, set `N8N_DATA_DIR` and `QDRANT_DATA_DIR` to the original absolute directories before starting. Preserve custom container names with `N8N_CONTAINER_NAME` and `QDRANT_CONTAINER_NAME`. Keep the original Compose project name for existing named volumes. Read the [upgrade and backup notes](DEPLOYMENT.md) first.

### 2. Start the local stack

Run from the repo root in either shell. On Linux the container runs as UID 1000 and needs write access to `database/` and read access to the profile.

```sh
cd agent_service
docker compose config --quiet
docker compose up -d --build --wait
docker compose ps
cd ..
```

| Local service | Open or use |
| --- | --- |
| Lead desk | [localhost:8000/app](http://localhost:8000/app) · Enter the team token. Choose **Sign out** when done. |
| API | [Health](http://localhost:8000/health) · [Public brand](http://localhost:8000/brand) · [Manifest](http://localhost:8000/manifest.json) |
| n8n | [localhost:5678](http://localhost:5678) · Set up the owner account before importing a workflow. |
| Mailpit | [localhost:8025](http://localhost:8025) · Local SMTP on port `1025` |
| Qdrant | Loopback HTTP `6333` and gRPC `6334`. Embeddings are optional. |

The development stack binds ports to loopback. SQLite lives at `database/db.sqlite3` on the host and `/data/db.sqlite3` inside the API container. Startup initializes or upgrades its schema. A fresh desk is empty until you collect or submit a lead.

## Rebrand the desk

Edit **`brand_profile.yaml`**. Changes to local overrides survive normal template updates. Recreate just the API after a profile or environment change, especially if your editor replaces files on save.

```sh
cd agent_service
docker compose up -d --no-deps --force-recreate --wait agent_service
cd ..
```

1. Set `company_name`, `company_summary`, `sender_name`, `sender_role`, `website_url`, `tagline` and `opt_out_line`. Use a real opt-out process.
2. Choose `branding.app_title`, `short_name` and a quoted six-digit hex `accent_color`. Check `/brand` and reload `/app`. Only company name, title, short name, accent and tagline are public. Keep personal contact details and secrets out of them.
3. Replace `offer_services` as a list. Give each offer a unique `key`, a display `name`, a `summary`, relevant `ideal_gaps` and a `pitch_angle`. Optional `keywords` match inbound requests. The angle follows “Could [company] help you …?”.
4. In `gap_rules`, change `enabled`, `weight` (integer 0–10) and `label`. Missing observations do not count as failed checks. Higher weights rank first. Each matched service contributes its strongest weight to a combined bonus capped at three points. Disabled checks disappear. Review counts, rating and a missing website also affect the score. Incoming enquiries score 9.
5. Edit `email_template.subject_template` and `body_template`. Supported names include `{business_name}`, `{city}`, `{gap_summary}`, `{recommended_service}`, `{pitch_statement}`, `{company_name}`, `{sender_name}`, `{sender_role}`, `{website_url}`, `{tagline}` and `{opt_out_line}`. Unknown names expand to empty text. Only simple fields are allowed. Preview saved drafts before sending because earlier analysis may still contain previous copy.

For example, a solar team could use this offer. A missing form is an observation about the page. It provides no evidence that the business needs solar panels.

```yaml
offer_services:
  - key: roof_survey
    name: Roof survey
    summary: Assess available roof space for a potential installation.
    ideal_gaps: []
    keywords: [solar, panels, roof survey]
    pitch_angle: arrange a roof survey
gap_rules:
  NO_OPEN_GRAPH: {enabled: false}
```

The Python loader checks `BRAND_PROFILE_PATH`, then the root `brand_profile.yaml`, then `brand_profile.example.yaml`. An explicitly configured missing file is an error. Relative environment paths resolve from `agent_service/` first. Prefer `../brand_profile.yaml` for both host and Compose. Compose uses the example if the variable is blank and mounts the selected file read-only. Nonempty `COMPANY_NAME`, `SENDER_NAME` and `WEBSITE_URL` override profile values. Export these variables in the shell for the standalone scraper. It does not inherit the API container's environment.

### Optional knowledge and AI

Local qualification works without API keys. To enable drafting with `gemini-3.5-flash-lite`, configure `GEMINI_API_KEY` or its alias `GOOGLE_API_KEY`. The application selects the first nonempty key in that order. Model failure falls back to local copy.

For retrieval, run Ollama on the host and make its API reachable privately from Docker. Pull the configured 768-dimensional embedding model with `ollama pull nomic-embed-text`. Development Compose uses `http://host.docker.internal:11434` through `COMPOSE_OLLAMA_URL` and `http://qdrant:6333` for Qdrant. Use the production `embeddings` profile on a private host as described in [deployment](DEPLOYMENT.md).

- `ENABLE_BRAND_RAG=1` indexes reviewed UTF-8 `.md` and `.txt` files recursively under `rag_knowledge_dir` for high-fit leads. [Sample documents](rag_knowledge/README.md) are public. Set `rag_knowledge_dir: rag_knowledge/local/` for private documents only. The local subfolder is ignored by Git. Missing and empty folders yield no context.
- `ENABLE_LEAD_RAG=1` separately enables website indexing for stored high-fit Maps leads. Keep both flags at `0` until needed.
- Qdrant uses `lead_documents` by default. Use `qdrant_collection` in your private YAML to retain an existing compatible collection. Revisions separate updated brand documents from previous chunks. Superseded data stays in Qdrant until you remove it under your retention policy.
- Review the data you send to embeddings and Gemini. Retrieved passages can appear in prompts. Never include credentials or sensitive customer records.

## Offline tests and sandbox

Use a Python 3.11 virtual environment at the repository root for these commands. The same environment can run the standalone scraper. No activation is required.

**Windows PowerShell**

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r agent_service/requirements.txt
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe scripts/run_sandbox_test.py --dry-run
```

**macOS and Linux**

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt -r agent_service/requirements.txt
.venv/bin/python -m pytest -q
.venv/bin/python scripts/run_sandbox_test.py --dry-run
```

The tests use temporary SQLite files and mocked providers. The dry run uses one synthetic business, mocks Gemini and Telegram, checks signed events with a local simulator and verifies a capture in [Mailpit](http://localhost:8025). If Mailpit is unavailable the runner reports mocked SMTP. A mock does not establish inbox delivery. The temporary database is removed after the run.

## Collect leads

Edit `categories.txt` and `locations.txt` with one entry per line. Start with one category and one location. Only collect and use information you have permission to process. Review the applicable service terms, source restrictions and consent requirements. Stop at access challenges.

The following commands make real web requests. Use the environment from the previous section, from the repository root.

**Windows PowerShell**

```powershell
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe lead_generator.py
```

**macOS and Linux**

```sh
.venv/bin/python -m playwright install chromium
.venv/bin/python lead_generator.py
```

On Linux, use `python -m playwright install --with-deps chromium` with that environment's Python if system dependencies are missing. To run without a desktop, set `$env:SCRAPER_HEADLESS="true"` in PowerShell or `export SCRAPER_HEADLESS=true` in a POSIX shell. A headless pause exits with code 2. Check `progress.json` before resuming. [config.py](config.py) defines timed sessions, pacing and worker limits.

The host scraper writes to the same default SQLite file as local Compose. Keep reports under `outputs/` private, including workbooks, `dashboard.html`, `ai_lead_pitches.xlsx`, and `CRM_Exports/`. Do not publish screenshots, progress, backups or logs. For protected API collection, `AUTO_SCRAPE_ENABLED=true` permits `POST /scraper/run`. Check progress with `GET /scraper/jobs/{job_id}`. Leave it off for manual collection.

## Connect n8n

Import [the standard workflow](agent_service/n8n_workflows/forcrux_lead_pipeline.json) into the local editor as an inactive draft. Its filename is retained for compatibility. Leave an existing working installation alone unless you intend to replace its workflow.

1. Create a **Header Auth** credential named `Lead Desk Team (X-Team-Token)`. Its header name is `X-Team-Token`. Its value is the actual `TEAM_ACCESS_TOKEN` from your private environment, without a Bearer prefix. Select that credential on **Filter Leads**, **Fetch Pending Leads** and **Analyze Lead**.
2. The schedule runs every 15 minutes. It calls `POST /leads/filter`, reads `GET /leads/pending?limit=10`, splits `leads`, then calls `POST /analyze-lead` for each item. The base URL is `http://agent_service:8000` inside Compose. If the API runs directly on the host, use `http://host.docker.internal:8000` and restrict access to the trusted Docker network.
3. The true branch of `should_alert` sends a real internal Telegram message. Select a `Lead Desk Telegram` credential and replace `YOUR_TELEGRAM_CHAT_ID` privately in the editor. Keep the template clean. API environment settings for Telegram are separate.
4. Review every node and publish only after approving the destinations. Run one schedule against each database. The [optional daily workflow](agent_service/n8n_workflows/optional_auto_outreach_and_scrape.json) can scrape and send email when enabled. Do not activate it alongside the standard consumer.

### API and team actions

Keep tokens in headers. Never place them in links or browser-side form code. Send web enquiries from a trusted backend. The [deployment guide](DEPLOYMENT.md#website-forms) includes an example.

| Route | Access and purpose |
| --- | --- |
| `GET /health`, `GET /brand`, `GET /app`, `GET /manifest.json` | Public status and presentation. The desk needs a token to load records. |
| `POST /webhooks/contact-form` | `X-API-Key` with the `INGEST_API_KEY` value. Send a name and at least one valid email or international phone number. |
| `GET /leads/team`, `GET /automation/status` | `X-Team-Token` for the team queue, modes, quota and recent filter activity. |
| `POST /leads/{lead_id}/feedback` | Team decision and optional notes. Approve, skip, mark contacted, hand off, schedule a call or record an opt-out. Approval by itself sends nothing. |
| `GET /outreach/email-preview/{lead_id}`, `POST /outreach/send-email` | Team-only preview and delivery. The desk submits the lead ID and preview ID with explicit approval. |
| `GET` and `POST /webhooks/whatsapp` | Optional account verification and signed inbound events. Keep Cloud delivery off until separately configured and approved. |

## Move to a private deployment

1. Follow [deployment and backups](DEPLOYMENT.md). Production Compose uses private networking and named volumes, including `app_data` for SQLite. Preserve the volume set, encryption key and project name during upgrades. Use `docker compose config --quiet` to validate without rendering secrets. Never use `down -v` for a routine update.
2. Put the desk and n8n behind HTTPS and identity-based access. Expose only required webhook paths. `ENABLE_API_DOCS=false` keeps `/docs`, `/redoc` and `/openapi.json` disabled. Keep access logs and proxy query logging off for sensitive routes. The desk holds the team token in memory. It clears session data on sign-out and page exit.
3. Rehearse with an isolated database. Use `EMAIL_PROVIDER=mailpit` for local capture. To test Gmail or Resend, use only authorized addresses in `TEST_EMAIL_ALLOWLIST`. Follow [production cutover](PROD_CUTOVER.md) for the separate live command and provider settings. A live run can call Gemini, send real email and notify Telegram.
4. Review the recipient, consent, copy, opt-outs, quotas and duplicate protections before enabling any production sender. Manual approval can deliver with `AUTO_EMAIL_ENABLED=false`. `SENT` means provider acceptance. `SENT_SANDBOX` and `SENT_SANDBOX_FALLBACK` mean local capture. Investigate uncertain attempts before any retry.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Sign-in fails | A 401 means the supplied team credential did not match. A 503 can indicate missing configuration. Recreate the API after changing the environment. |
| Profile did not change | Check the mounted file, environment overrides and `/brand`. Restart only the API after switching profiles. |
| Empty queue | Confirm both processes use the same database. Check the filter, pending count, schedule and decision history. |
| Empty n8n editor after an upgrade | Stop before publishing anything. Compare existing volume sources and the Compose project name with the prior deployment. Preserve the encryption key. |
| No alert or email | Check the high-fit gate, workflow state and credentials. Review the desk's sandbox status and quota. Examine sanitized attempt statuses before retrying. |

## Project

[Contributing](CONTRIBUTING.md) · [Release notes](RELEASE_NOTES.md) · [MIT license](LICENSE)
