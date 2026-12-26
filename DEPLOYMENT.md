# Lead Desk deployment

## Start on one host

Use one copy of the database and one API listening on port 8000. Back up the existing database using SQLite's backup command before rollout. Save the n8n data directory and its encryption key. Stop any local Uvicorn process on that port before starting the containerized API. A running development server with autoreload will apply migrations as soon as it sees updated Python files.

From the repository root in PowerShell, prepare a fresh environment only if one is missing.

```
Set-Location agent_service
if (!(Test-Path ../brand_profile.yaml)) { Copy-Item ../brand_profile.example.yaml ../brand_profile.yaml }
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

Set separate high-entropy TEAM_ACCESS_TOKEN and INGEST_API_KEY values in the untracked .env. Use a password manager to generate and store each value securely. Existing installations should add missing names without replacing their keys. The team and form routes return 503 if their respective secret is absent. Restart the API after changes. New local installations use named volumes. Before upgrading a bind-mounted installation, set `N8N_DATA_DIR` and `QDRANT_DATA_DIR` to the existing host directories. Preserve `N8N_CONTAINER_NAME` and `QDRANT_CONTAINER_NAME` if needed. Set `BRAND_PROFILE_PATH=../brand_profile.yaml` for your copy. Both Compose stacks mount it and `rag_knowledge/` read-only. Make the database directory writable by container UID 1000. Check existing volume paths before redeploying.

```powershell
docker compose config --quiet
docker compose up -d --build --wait
docker compose ps
Invoke-RestMethod http://127.0.0.1:8000/health
```

For local development instead, install `python -m pip install -r requirements.txt` in the agent's Python 3.11 virtual environment inside agent_service. Run `uvicorn main:app --reload --no-access-log`. If needed, start just the other services with `docker compose up -d n8n qdrant`. Set the n8n URL to a reachable private host when developing outside Compose. Keep the API off untrusted interfaces.

From the repository root, run `python database/upgrade.py` to migrate separately. API startup and scraper initialization already do this. The migration inspects SQLite columns, adds missing ones and creates feedback and webhook event tables. It does not delete rows. Run `python agent_service/migrate_and_filter.py` in the agent environment to apply the deterministic filter. Only pending or unclassified rows are considered. Explicit form enquiries bypass the review threshold. Run `python -m pytest -q` at the root with the agent dependencies installed. Tests use temporary databases and mocked integrations.

## Connect n8n and the team

Import [forcrux_lead_pipeline.json](agent_service/n8n_workflows/forcrux_lead_pipeline.json) as an unpublished workflow. The export contains named credential references with no IDs. n8n can resolve them by name during CLI import. Check both references before publishing. Never run two published schedules against the same database.

1. Create one **Header Auth** credential named `Lead Desk Team (X-Team-Token)`. Enter `X-Team-Token` in Name and the actual `TEAM_ACCESS_TOKEN` value from `agent_service/.env` in Value, without quotes or a Bearer prefix. Assign it to Filter Leads, Fetch Pending Leads and Analyze Lead. Keep the token in the credential store. The workflow requires no access to environment variables.
2. Every 15 minutes the schedule runs `POST /leads/filter`, then `GET /leads/pending?limit=10`. Split Out passes each lead object to `POST /analyze-lead`. All three URLs use `http://agent_service:8000` on the Compose network. If Uvicorn runs on the host, change the base of all three to `http://host.docker.internal:8000` and allow access only from your trusted Docker network. A loopback-only server may be unreachable from Docker.
3. Select a Telegram API credential named `Lead Desk Telegram` on Send a text message and replace `YOUR_TELEGRAM_CHAT_ID` with the private team's chat ID. Only the true branch of `should_alert` sends the internal alert. It escapes HTML, disables previews and shows one draft link when available. Opening the link requires a person to press Send. Before publishing, unpublish the old schedule. For optional callback buttons validate the Telegram chat and sender against a team allowlist, then map callback IDs to feedback. Never include tokens in callback data.
4. Open `/app` over HTTPS on each phone, enter the shared team token and choose Add to Home Screen. The sign-in shell, static assets, health status, public branding and manifest require no team token. Keep `ENABLE_API_DOCS=false` to disable `/docs`, `/redoc` and `/openapi.json`. If enabled, protect all three behind the same access control as the dashboard. The token stays in memory and Sign out clears it. Lead data comes from `GET /leads/team?limit=50&offset=0`. Filters operate on loaded rows. Lock shared devices when done. Rotate the token when a teammate leaves.
5. `POST /leads/{lead_id}/feedback` accepts `{"decision":"APPROVED","notes":"Reviewed"}` with the team header. Decisions include APPROVED, SKIPPED, CONTACTED, HANDED_OFF, CALL_SCHEDULED and OPTED_OUT. Opening a draft does not send or record contact. Mark Contacted after sending. Skip closes a lead. Manual handoff and scheduled calls suppress automatic replies. Feedback history retains timestamps and notes.

## Website forms

Submit from a trusted server with `X-API-Key` set to INGEST_API_KEY. Never ship the key to browser JavaScript. Run this example only against a test instance with the key exported in the shell.

```powershell
$body = @{
  name = "Demo"
  company = "Sample Studio"
  email = "demo@example.org"
  website = "https://example.org"
  message = "Can we discuss online booking?"
  source = "homepage"
  utm_campaign = "spring"
} | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/webhooks/contact-form -ContentType application/json -Headers @{"X-API-Key"=$env:INGEST_API_KEY} -Body $body
```

Include a name and at least one of email or phone. Use country-code numbers. Omit unused optional fields. UTM fields include utm_source, utm_medium, utm_campaign, utm_term and utm_content. The source is always WEBSITE_FORM. The submitted source is stored separately. A matching normalized email or phone returns the existing lead_id and duplicate=true without changing previous decisions or replacing the original message. Use a separate inbox if every repeat submission must be retained.

## Optional WhatsApp and AI

Draft links are the default. Confirm consent, number and copy before sending. No automated cold sends are scheduled. For Cloud, set TEST_MODE=false, WHATSAPP_MODE=cloud_api and AUTO_WHATSAPP_ENABLED=true and configure WHATSAPP_PHONE_ID, WHATSAPP_TOKEN, WHATSAPP_GRAPH_VERSION (the version enabled for the app), WHATSAPP_VERIFY_TOKEN and WHATSAPP_APP_SECRET. Configure `https://<your-host>/webhooks/whatsapp` for verification and message notifications. GET verifies the challenge. POST checks the raw body signature and phone ID. Avoid logging query strings. Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID for the intended private handoff chat. These credentials are separate from n8n's credential store.

A known sender's exact approved greeting or FAQ can receive the reviewed local response only when AUTO_WHATSAPP_ENABLED=true and WHATSAPP_AUTO_REPLY=1, the inbound timestamp is under 23 hours old and LangGraph retrieves the same approved question from Qdrant with score at least 0.90. Review the allowlist in `outreach/handoff.py` first. Start a reachable Ollama instance with `ollama pull nomic-embed-text`. Set COMPOSE_OLLAMA_URL to the private embedding service if using Compose. From agent_service seed the approved questions with `docker compose exec agent_service python -c "import main; from outreach.handoff import seed_faq; seed_faq()"`. Keep auto-reply off until the review and retrieval test are complete. Never expose Ollama publicly.

Buying intent, scheduling, negotiation, voice or media, unknown senders, unavailable retrieval and all other unmatched questions pause automation and trigger an urgent Telegram alert. Explicit opt-outs close the lead. Unknown senders create a WHATSAPP record. The service stores provider IDs for replay protection. A failed Telegram delivery returns 503 after persisting the handoff. Redelivery retries the pending alert. Monitor `SELECT count(*) FROM outreach_events WHERE alert_pending=1` and check the queue manually if delivery stops. The provider's send_template method is for manually authorized, approved templates. Validate the applicable session and consent before using provider methods. See Meta's [text](https://www.postman.com/meta/whatsapp-business-platform/request/8gvd47s/send-text-message) and [template](https://www.postman.com/meta/whatsapp-business-platform/request/o65u5m5/send-message-template-text) examples.

Optional Gemini polishing (`gemini-3.5-flash-lite` in `graph.py`) uses GEMINI_API_KEY or GOOGLE_API_KEY only for fit scores of at least 7. Scoring is local. Without a key, or on model failure, the deterministic pitch is used. Set ENABLE_LEAD_RAG=1 only when Qdrant and Ollama are ready. Website indexing is limited to stored high-fit Maps leads. Incoming form URLs are never fetched by this pipeline. Verify the model identifier available to your account before activation.

## Scraping and additional sources

Use a separate scraper environment at the repository root. Run `python -m pip install -r requirements.txt`, `python -m playwright install chromium` and `python lead_generator.py`. Export PROXY_ENABLED and CACHE_TTL_SECONDS to that process. A local proxies.txt accepts one HTTP, HTTPS or SOCKS5 URL per line. Use unauthenticated SOCKS5 for Chromium. A depleted pool falls back to direct connections with delays, so avoid enabling this setup where IP isolation is required. Challenges and unrecognized feeds pause the run. Review the screenshot, address access or consent manually, then restart the CLI. Respect site terms and rate limits.

The fetcher caches successful responses for 1,800 seconds by default. Expired files are replaced on the next fetch. Restrict access and periodically clean cache, screenshots and exports. Load buckets are under one second, one to three seconds and over three seconds. HTTPS is checked at the final URL. Form and booking checks inspect markup and broken placeholders only. They never submit forms or test a complete booking. Robots and sitemap probes check conventional paths. Missing social links refer to the observed profile and pages. Confirm the facts before sending a pitch.

Prioritize permissioned directory exports from later search pages, chamber listings or directories such as Justdial, Sulekha, IndiaMART or Clutch. Review visible gaps such as missing sites, insecure pages and poor local visibility. For MANUAL_SOCIAL, select active Instagram or LinkedIn businesses lacking a site or booking link. These are import adapters. They do not automate directory or social searches. Supply a stable external_id per source. Use the master DB host to import.

```python
import sqlite3
from database.upgrade import database_path
from providers.provider_manager import get_provider

with sqlite3.connect(database_path()) as db:
    provider = get_provider("manual_social")  # or directory_seo
    provider.ingest(db, {"external_id": "demo-1", "name": "Demo",
                         "category": "Studio", "location": "City",
                         "links": ["https://instagram.com/example"]})
```

## Safe automation and team controls

Read [sandbox testing and production cutover](PROD_CUTOVER.md) before enabling integrations. Test mode is on by default. Gmail and Resend require an exact allowlist match in this mode. The local stack includes Mailpit on loopback ports 1025 and 8025. Production isolates Mailpit behind the optional sandbox profile with no host ports.

All three AUTO flags default to false, even if omitted from an existing environment. After editing the environment, recreate the API with `docker compose up -d --no-deps --force-recreate --wait agent_service` from `agent_service/`. On the VM use the production file and environment arguments below. A plain restart keeps old environment values. Keep real secrets out of workflow exports, logs, shell history and version control.

The dashboard calls `GET /health` and authenticated `GET /automation/status` on login and refresh. The Telegram badge uses the most recent successful filter call. ON means a check-in within 18 minutes. The next time is that check-in plus 15 minutes. A manual filter call also updates the estimate. Check n8n Executions for the actual run and delivery outcome. A daily-only workflow has a different cadence.

### Email

1. Choose a provider and a sender authorized for the audience. Gmail uses `GMAIL_USER` and `GMAIL_APP_PASSWORD` with STARTTLS on port 587. Enable two-step verification and create a dedicated [Google App Password](https://support.google.com/accounts/answer/185833) if eligible. Resend uses `RESEND_API_KEY` and a plain `EMAIL_FROM` address on your verified domain. Set `EMAIL_PROVIDER=gmail_smtp` or `EMAIL_PROVIDER=resend`. A blank choice prefers configured Gmail. Only test mode permits a local Mailpit fallback. Production never retries through another provider.
2. With no provider the Send button is disabled. With credentials and `AUTO_EMAIL_ENABLED=false`, an authenticated teammate can review one draft and explicitly confirm **Send Approved Email**. This action sends live mail. The separate **Approve** feedback button only records a decision. The send endpoint accepts the stored lead ID and a strict boolean `approved_by_team`. It never accepts a caller-supplied recipient. The UI passes the preview fingerprint from `GET /outreach/email-preview/{lead_id}` so changed drafts need fresh review. Every team-token holder can authorize delivery.
3. For unattended delivery, set `AUTO_EMAIL_ENABLED=true` only after reviewing recipients, consent and copy. The 15-minute workflow remains Telegram-only. Choose the gated daily workflow below to initiate sends. It submits `POST /outreach/send-email` with `approved_by_team=false` only on the high-fit branch. Missing credentials or authorization produces DRY_RUN.
4. The default `EMAIL_DAILY_LIMIT=25` counts reserved attempts from midnight UTC. Set zero to stop new deliveries, including approvals. SQLite serializes reservations before provider I/O, records `email_attempts`, and stores `email_sent_at` and `outreach_status` on the lead. An accepted send marks the conversation MESSAGE_SENT. Timeouts, failed provider calls or an interrupted SENDING reservation stay blocked against retries. Check provider receipts and the ledger before reconciling them manually. No automatic retry or fallback can send the same lead again.
5. The plain-text footer requests STOP replies. Monitor the sender inbox and select **Opt out** immediately on a refusal. There is no inbound email parser. This closes the lead and suppresses further attempts to the stored address. A skipped, closed or handed-off lead also cannot be emailed through this endpoint.

Keep a margin below provider limits. Personal Gmail can stop delivery around 500 messages per day and has separate recipient limits. [Google sending limits](https://support.google.com/mail/answer/22839). The Resend free plan has daily and monthly caps, including 100 emails per day. [Resend pricing](https://resend.com/pricing).

### Scheduled collection and the optional workflow

Review `categories.txt` and `locations.txt` at the repository root and keep batches small. Set `AUTO_SCRAPE_ENABLED=true` to authorize `POST /scraper/run` with `X-Team-Token`. A scheduler must still call it. Disabled returns 403, missing inputs 422 and a busy job 409. A 202 response includes a job ID. Poll `GET /scraper/jobs/{job_id}` with the same header. The API runs one headless CLI at a time under an OS lock in the database volume. It filters collected rows when the CLI exits. COMPLETED, FAILED, PAUSED or INTERRUPTED are terminal. Review challenges and checkpoints in `/data/scraper` inside the container before resuming. Completed batches are remembered. Supply new inputs for new work. Avoid starting a separate CLI against this database while a job is running.

* **Keep 15-minute alerts.** Schedule the API job separately. The following example goes in the VM administrator's UTC crontab and runs at 07:00 India time. The secret stays in the container. Only install this entry after enabling collection.

```cron
30 1 * * * cd /opt/lead-desk && /usr/bin/docker compose --env-file agent_service/.env -f agent_service/docker-compose.prod.yml exec -T agent_service python -c 'import requests, os; r = requests.post("http://127.0.0.1:8000/scraper/run", headers={"X-Team-Token": os.environ["TEAM_ACCESS_TOKEN"]}, timeout=15); r.raise_for_status()'
```

* **Optional daily alternative.** Import [optional_auto_outreach_and_scrape.json](agent_service/n8n_workflows/optional_auto_outreach_and_scrape.json) unpublished. Use the same Header Auth credential on every HTTP node, then assign the Telegram credential and private chat. At 07:00 in the workflow timezone it checks the mode, starts collection if enabled, waits for completion and processes up to ten pending leads. Disabled collection skips directly to filtering. An incomplete job stops the branch. High-fit leads go to Telegram and a separate email gate. Only publish this as a deliberate replacement for the queue consumer. Disable the other consumer and duplicate cron first. Running both can race for leads.
* **Optional GitHub Actions.** Use [scheduled_scrape.yml](.github/workflows/scheduled_scrape.yml) on a branch containing the workflow. GitHub requires the workflow on the default branch for manual dispatch and scheduled events. Set repository variable `AUTO_SCRAPE_ENABLED=true` separately and use Run workflow, or uncomment the UTC schedule when ready. Standard runners in public repos are free, private repositories have plan-based limits. [Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions). This is a separate runner database. Private repositories retain the artifact for one day. Public jobs discard results. Use the VM scheduler for direct ingestion. Never replace the live database with an artifact.

## Oracle A1 and Cloudflare rollout

This setup requires a Cloudflare-managed domain, VM capacity, an operator account and four confirmed teammate emails. An existing domain avoids a new registration cost. Check the checkout estimate and current free allowances in your home region. Free tiers can change and do not guarantee continuous availability.

### 1. Provision the VM

1. Create an Oracle Cloud account in the intended home region. [Oracle signup and card verification](https://www.oracle.com/cloud/free/faq/). Set a small budget alert and select only resources explicitly marked Always Free eligible.
2. In Compute → Instances, create an Ubuntu 24.04 ARM64 instance using `VM.Standard.A1.Flex`, **2 OCPUs and 12 GB memory**. Upload only the public SSH key. Give the boot volume enough room for images, Chromium and backups. Count all boot and block volumes in the tenancy toward the 200 GB allowance. A single eligible boot volume simplifies persistence under `/var/lib/docker`. Use a permanent mount there before installing Docker if using a separate volume.
3. Limit SSH to your administrator IP or use a bastion. Leave 80, 443, 5678, 6333, 6334, 8000 and 11434 closed inbound. Permit outbound DNS, HTTPS and tunnel connectivity. Restrict scraper egress to block cloud metadata and private addresses. Use one API replica and local storage.
4. Monitor disk, memory and availability. Oracle may reclaim an idle instance after seven days based on low CPU, network and A1 memory utilization. Quota and regional capacity also apply. Keep encrypted off-host backups. [Oracle Always Free resources and idle criteria](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm).

### 2. Install Docker and stage this revision

SSH as the Ubuntu user. Run these commands on a fresh VM using the [official Docker Ubuntu repository](https://docs.docker.com/engine/install/ubuntu/).

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl git
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
. /etc/os-release
sudo tee /etc/apt/sources.list.d/docker.sources >/dev/null <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: $VERSION_CODENAME
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
EOF
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker
sudo docker compose version
sudo install -d -m 0750 -o "$USER" /opt/lead-desk
```

Clone only after the intended revision exists on your remote. Substitute your repository URL below. For uncommitted work, securely transfer the reviewed source tree over SSH to the empty destination instead. Exclude secrets, databases, virtual environments, logs, caches, browser state and exports. A remote clone cannot contain local edits.

```bash
git clone --single-branch --branch main 'YOUR_REPOSITORY_URL' /opt/lead-desk
cd /opt/lead-desk
test -f agent_service/docker-compose.prod.yml
umask 077
test -e brand_profile.yaml || cp brand_profile.example.yaml brand_profile.yaml
test -e agent_service/.env || cp agent_service/.env.example agent_service/.env
chmod 600 agent_service/.env
nano agent_service/.env
```

Generate two distinct 32-byte random secrets with a password manager for `TEAM_ACCESS_TOKEN` and `INGEST_API_KEY`. Store them securely with the team and website backend respectively. Set `N8N_PUBLIC_HOST=automation.example.org` without protocol or path, and replace `TEAM_PUBLIC_HOST=desk.example.org` with your team hostname for reference. Substitute your domain throughout. Keep the profile readable by UID 1000, including after a restrictive `umask`. For a reviewed, non-secret file, `chmod 644 brand_profile.yaml` is sufficient inside the protected project directory. Keep sender credentials empty and all AUTO flags false. Gemini is optional. Local scoring and drafts work without a model. This build uses Ollama for embeddings when enabled.

### 3. Start private services and protect both sites

The production project name defaults to `lead-desk`. For an existing deployment, keep its original `COMPOSE_PROJECT_NAME` in `agent_service/.env` before the first upgrade so it reuses the same named volumes.

Run from `/opt/lead-desk`. Define this shell function again for new SSH sessions. Use `--env-file` explicitly so production always loads the intended file.

```bash
cd /opt/lead-desk
lead_compose() {
  sudo docker compose --env-file agent_service/.env -f agent_service/docker-compose.prod.yml "$@"
}
lead_compose config --quiet
lead_compose up -d --build --wait
lead_compose ps
lead_compose exec -T agent_service python -c 'import requests; requests.get("http://127.0.0.1:8000/health",timeout=5).raise_for_status()'
```

The equivalent startup command is `sudo docker compose -f agent_service/docker-compose.prod.yml up -d --build --wait` when Compose resolves the same environment. Never print expanded configuration with secrets. The three base containers have named volumes and publish no host ports. Limits for the API, n8n, Qdrant, optional Ollama and tunnel are 3584, 2048, 1280, 2560 and 256 MiB respectively. The total without the 128 MiB sandbox profile is 9.5 GiB, leaving room for the OS. Start without embeddings and monitor `sudo docker stats` during scrapes.

1. In Cloudflare Zero Trust select the Free plan for teams of fewer than 50, configure a trusted identity provider or email one-time PIN, and create **two self-hosted Access applications** before publishing any routes. Protect the entire `desk.example.org` and `automation.example.org` hostnames. Allow only a group with approved team identities. Remove any broader Allow or Bypass policy. Keep n8n login and the API team token enabled behind Access. [Access application setup](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/self-hosted-public-app/) and [free plan eligibility](https://www.cloudflare.com/plans/zero-trust-services/).
2. In Networks → Connectors create a remotely managed Cloudflare Tunnel for this VM. Put only its token in `CLOUDFLARE_TUNNEL_TOKEN` in the protected VM environment file. The tunnel profile runs the connector. Skip a second host installation. [Cloudflare Tunnel setup](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/get-started/create-remote-tunnel/).
3. Create the published application routes below in order. The final unmatched route must return 404. Configure the webhook hostname only for the two anchored paths. If the dashboard cannot enforce the regex, leave it unpublished until an exact-path rule is available. Do not bypass Access on the team or editor host. [Cloudflare ingress matching](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/local-management/configuration-file/).

| Host | Matching path | Tunnel service | Access |
| --- | --- | --- | --- |
| `desk.example.org` | All | `http://agent_service:8000` | Team identities |
| `automation.example.org` | All | `http://n8n:5678` | Team identities plus n8n login |
| `hooks.example.org` | `^/webhooks/(contact-form\|whatsapp)$` | `http://agent_service:8000` | Form backend key or Meta verification and signatures |
| Anything else | All | `http_status:404` | Denied |

4. Run `lead_compose --profile tunnel up -d --wait`. Visit `https://desk.example.org/app` and `https://desk.example.org/n8n`. The latter redirects to the separately protected editor hostname, where n8n can use root-relative assets. Set up the n8n owner account first. Verify a denied email cannot access either host and `https://hooks.example.org/app` gives 404. Requests without the website key must fail. WhatsApp stays disabled until deliberately configured. Apply webhook rate limits, avoid query logging and bypass caching for private data.
5. New volumes start empty. To migrate leads, pause the old consumer, take a consistent backup and restore it to the stopped destination before turning on any workflow. Securely transfer n8n data **with its encryption key** or configure fresh credentials and import the Telegram-only workflow as described above. A restored n8n database may contain active schedules. Keep exactly one copy running. For shared access, share the team token privately and give each teammate their own Access identity.
6. Optional local embeddings use `lead_compose --profile embeddings up -d --wait ollama` and `lead_compose --profile embeddings exec -T ollama ollama pull nomic-embed-text`. Seed reviewed FAQs with `lead_compose exec -T agent_service python -c 'import main; from outreach.handoff import seed_faq; seed_faq()'`. Leave `ENABLE_LEAD_RAG=0` unless website indexing is needed. Set `ENABLE_BRAND_RAG=1` independently to index approved knowledge. See the [profile guide](README.md#rebrand-the-desk). Recreate the API after changing settings.

### 4. Back up and recover

The image includes [backup_sqlite.sh](scripts/backup_sqlite.sh) as `backup_sqlite`. It uses SQLite online backup, checks the snapshot, compresses it, and removes matching `lead-desk-*.sqlite3.gz` files older than seven days only after success. The default database is `/data/db.sqlite3` and snapshots go to `/data/backups`. Confirm the timer runs in UTC. Test once, then add the second line to `sudo crontab -e` for daily backup at 02:15 UTC.

```bash
lead_compose exec -T agent_service backup_sqlite
15 2 * * * cd /opt/lead-desk && /usr/bin/docker compose --env-file agent_service/.env -f agent_service/docker-compose.prod.yml exec -T agent_service backup_sqlite
```

Copy snapshots to separate encrypted storage regularly. Check recovery with `gzip -dc snapshot.sqlite3.gz > restored.sqlite3` in an empty private directory and run `sqlite3 -readonly restored.sqlite3 'PRAGMA integrity_check;'`. Require `ok`. Pause all writers, preserve the previous database and sidecars, then restore to an empty target volume with ownership 1000:1000. Verify counts, opt-outs, email claims and team access before resuming. Save n8n's volume including its encryption key and Qdrant snapshots separately. Keep volume deletion out of normal updates.

### Free-tier caveats

* SQLite on the VM is the supported store. [Neon](https://neon.com/pricing) offers free Postgres with a 1 GB per-project storage allowance and compute limits at this review. A move to Postgres requires porting SQLite migrations, transaction locks, placeholders, phone handling and backup procedures before switching `DATABASE_URL`. Validate a staged import first.
* [Render free Postgres](https://render.com/docs/free) expires after 30 days. [Supabase](https://supabase.com/kb/faqs/platform/free-project-pausing) may pause free projects after a week of inactivity. [Qdrant Cloud](https://qdrant.tech/documentation/cloud/create-cluster/) can suspend inactive free clusters after one week and delete them after four. This setup runs Qdrant locally.
* A `wa.me` link opens an editable draft. Cloud API messages can incur fees. Check the current India rate card and account eligibility, including the October 2026 service-message changes and any applicable monthly allowance, before enabling replies. [Meta pricing](https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing). Also check Gemini quotas in the actual project before enabling model calls.

## File inventory

| Change | Files | Purpose |
| --- | --- | --- |
| Updated | [agent_service/n8n_workflows/forcrux_lead_pipeline.json](agent_service/n8n_workflows/forcrux_lead_pipeline.json) | Filter pending leads, authenticate all API calls and prepare high-fit team alerts. |
| Updated | [lead_generator.py](lead_generator.py), [providers/google_maps/selectors.py](providers/google_maps/selectors.py), [antidetect.py](antidetect.py) | Use ordered selectors, shared enrichment and resumable queue processing. |
| Added | [providers/google_maps/navigation.py](providers/google_maps/navigation.py) | Pause safely and capture challenges before closing Chromium. |
| Updated | [config.py](config.py), [proxy_manager.py](proxy_manager.py), [requirements.txt](requirements.txt) | Configure health, cooldowns, direct retries and SOCKS support. |
| Added | [site_fetch.py](site_fetch.py), [public_web.py](public_web.py) | Fetch and cache HTTP pages, check public destinations and render shells. |
| Updated | [website_crawler.py](website_crawler.py), [validator.py](validator.py), [ai_analyzer.py](ai_analyzer.py) | Normalize profiles and extract observations for pitch exports. |
| Added | [database/upgrade.py](database/upgrade.py), [lead_signals.py](lead_signals.py) | Apply the additive migration and compute scores, gaps and pitches. |
| Updated | [database/db.py](database/db.py) | Store technical observations alongside existing Maps records. |
| Added | [providers/imports.py](providers/imports.py) | Import directory and social records using stable source IDs. |
| Updated | [providers/provider_manager.py](providers/provider_manager.py) | Register the import adapters. |
| Updated | [agent_service/main.py](agent_service/main.py), [agent_service/migrate_and_filter.py](agent_service/migrate_and_filter.py) | Serve form, team, filter and analysis endpoints and reuse stored facts. |
| Added | [agent_service/lead_store.py](agent_service/lead_store.py) | Validate credentials and requests and persist deduplicated forms and feedback. |
| Updated | [agent_service/graph.py](agent_service/graph.py), [agent_service/rag_pipeline.py](agent_service/rag_pipeline.py) | Keep scoring local and make model and vector calls optional. |
| Added | [agent_service/outreach/providers.py](agent_service/outreach/providers.py), [agent_service/outreach/handoff.py](agent_service/outreach/handoff.py) | Build drafts, handle signed Cloud events and escalate to Telegram. |
| Added | [agent_service/static/index.html](agent_service/static/index.html), [agent_service/static/desk.css](agent_service/static/desk.css), [agent_service/static/desk.js](agent_service/static/desk.js) | Display a responsive queue with authenticated actions. |
| Added | [agent_service/static/icon.svg](agent_service/static/icon.svg), [agent_service/static/manifest.json](agent_service/static/manifest.json), [agent_service/static/sw.js](agent_service/static/sw.js) | Provide a pinnable shell without storing lead data offline. |
| Updated | [.gitignore](.gitignore), [agent_service/.env.example](agent_service/.env.example) | Exclude local secrets and document configuration. |
| Added | [.dockerignore](.dockerignore), [agent_service/Dockerfile](agent_service/Dockerfile) | Limit build inputs and run the agent as a non-root user. |
| Updated | [agent_service/docker-compose.yml](agent_service/docker-compose.yml), [agent_service/requirements.txt](agent_service/requirements.txt) | Wire containers and checks. Convert the lock file to UTF-8 and restrict pywin32 to Windows. |
| Updated | [agent_service/test_agent.py](agent_service/test_agent.py) | Isolate API tests and cover scoring, credentials, feedback and messaging. |
| Added | [tests/test_upgrade.py](tests/test_upgrade.py) | Check extraction, retries, cache, migration and resume behavior offline. |
| Updated | [README.md](README.md) | Point quick start instructions to the new setup. |
| Added | [DEPLOYMENT.md](DEPLOYMENT.md) | Document operation, hosting, integration limits and file changes. |
| Added | [agent_service/outreach/email_sender.py](agent_service/outreach/email_sender.py), [agent_service/scraper_runner.py](agent_service/scraper_runner.py) | Review and reserve email deliveries, run the locked CLI in the background. |
| Added | [agent_service/n8n_workflows/optional_auto_outreach_and_scrape.json](agent_service/n8n_workflows/optional_auto_outreach_and_scrape.json), [.github/workflows/scheduled_scrape.yml](.github/workflows/scheduled_scrape.yml) | Optional unpublished daily and manual collection jobs. |
| Added | [agent_service/docker-compose.prod.yml](agent_service/docker-compose.prod.yml), [scripts/backup_sqlite.sh](scripts/backup_sqlite.sh), [.gitattributes](.gitattributes) | Private ARM64 stack and online backups with Unix line endings. |
