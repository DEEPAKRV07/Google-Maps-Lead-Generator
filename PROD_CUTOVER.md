# Lead Desk sandbox and production cutover

Keep secrets in the ignored `agent_service/.env` or an equivalent deployment secret store. Use separate credentials for tests and production. Never post the values in a chat, Git history, screenshot or workflow JSON. Complete the [local setup](README.md#quick-start) first. Run these commands from the repository root with the agent environment activated.

## Run a local check

```powershell
docker compose -f agent_service/docker-compose.yml up -d --build --wait
python scripts/run_sandbox_test.py --dry-run
python scripts/whatsapp_simulator.py
```

The second command includes the WhatsApp check. The third runs just that check. Omit `--dry-run` for the same safe default. Use the Python environment from `agent_service/.venv` if the host has no agent dependencies. Both commands run the FastAPI application against a new temporary SQLite file and delete the file afterward. The synthetic business, quota and outreach log stay out of the live CRM and n8n queue.

Dry runs mock Gemini and Telegram. They submit one synthetic message to [local Mailpit](http://localhost:8025) and verify the unique subject and destination via `/api/v1/messages`. When Mailpit is offline the dry run uses a mocked SMTP client and says so. A local capture is kept in the Mailpit inbox until cleared or the disposable container is removed. Keep access local. The test checks real signature verification and signed events against a loopback Graph simulator. It cannot verify handset delivery, Meta template approval or a live conversation window.

## One consented test using external services

1. Keep `TEST_MODE=true`. Set `TEST_EMAIL_ALLOWLIST` to exactly one personal address you control. The API accepts multiple comma-separated addresses, while the runner requires one unambiguous recipient. Never include scraped contacts.
2. Configure `GEMINI_API_KEY` or its alias `GOOGLE_API_KEY`. If both are set the former takes precedence.
3. Choose `EMAIL_PROVIDER=gmail_smtp` with `GMAIL_USER` and `GMAIL_APP_PASSWORD`, or `EMAIL_PROVIDER=resend` with `RESEND_API_KEY`. Resend can use `EMAIL_FROM=onboarding@resend.dev` for the account's own test inbox. Keep `EMAIL_SANDBOX_FALLBACK=true` and start Mailpit.
4. Supply the test bot's `TELEGRAM_BOT_TOKEN` and a private, positive numeric `TELEGRAM_CHAT_ID` in the API environment. n8n credentials are independent. Start the bot from the designated private chat first.
5. Only with explicit permission, invoke `python scripts/run_sandbox_test.py --live` once. This authorizes a real Gemini call, one allowlisted email attempt and one urgent Telegram test alert. WhatsApp always uses the simulator in this CLI. A preflight failure stops before external calls. A later failure can occur after earlier steps have completed. Inspect previous results before rerunning.

## Settings to change

| Variable | Sandbox | Production |
| --- | --- | --- |
| `TEST_MODE` | `true` by default | Set `false` last |
| `TEST_EMAIL_ALLOWLIST` | Only personal addresses you control, empty blocks external email | Clear |
| `EMAIL_PROVIDER` | `gmail_smtp`, `resend` or `mailpit` | `gmail_smtp` or `resend` |
| `GMAIL_USER`, `GMAIL_APP_PASSWORD` | Test mailbox and application password | Verified work mailbox and separate work application password if using Gmail |
| `RESEND_API_KEY`, `EMAIL_FROM` | Test credentials and onboarding sender or verified sender | Production key and verified work sender if using Resend |
| `EMAIL_SANDBOX_FALLBACK` | `true` | `false` |
| `MAILPIT_SMTP_HOST`, `MAILPIT_SMTP_PORT`, `MAILPIT_API_URL` | `mailpit`, `1025`, `http://mailpit:8025` in Compose. Use `localhost` for a host API. | Leave unused and omit the `sandbox` profile |
| `WHATSAPP_MODE` | `simulator` | `draft` for manual links, `cloud_api` for authorized Meta use |
| `WHATSAPP_API_BASE_URL` | The simulator supplies a temporary loopback origin | Clear to select `https://graph.facebook.com` |
| `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_ID`, `WHATSAPP_GRAPH_VERSION` | Leave empty. The runner supplies synthetic values. | Supply a Meta token, business phone number ID and supported Graph version for Cloud |
| `WHATSAPP_APP_SECRET`, `WHATSAPP_VERIFY_TOKEN` | Temporary values in the runner | Meta app secret and private verification token for Cloud |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Test bot and private chat | Dedicated team bot and approved team group ID |
| `AUTO_EMAIL_ENABLED`, `AUTO_WHATSAPP_ENABLED`, `AUTO_SCRAPE_ENABLED` | `false` | Leave `false` until separately approved |
| `WHATSAPP_AUTO_REPLY` | `0` | Keep `0` until the approved FAQ index is ready and reviewed |

## Roll out and verify

1. Pause optional jobs. Update the production n8n Telegram credential and destination separately if moving alerts to the team. Keep one queue consumer active. The existing 15-minute workflow sends internal alerts independently of test-mode email settings.
2. Change the environment on the destination. Recreate the API to load new variables. Use `docker compose -f agent_service/docker-compose.yml up -d --no-deps --force-recreate --wait agent_service` locally. For the VM, follow [deployment instructions](DEPLOYMENT.md) using `docker-compose.prod.yml`. Keep Mailpit off public networks. Only the development stack publishes its ports to loopback.
3. Refresh `/app` and check modes, the email quota and the selected recipient. In production, explicit **Send Approved Email** can deliver real mail even with automatic email disabled. Manual `wa.me` links can open real chats. Review permission and consent before using either.
4. After Meta setup, enable `AUTO_WHATSAPP_ENABLED=true` to accept verified Cloud webhooks. Keep automated replies disabled until retrieval is tested. The CLI does not switch to a live Meta account.
5. Review `email_attempts`. A disallowed test address records `BLOCKED_TEST_MODE`. Native acceptance records `SENT`. A direct Mailpit capture records `SENT_SANDBOX`. A successful fallback records `SENT_SANDBOX_FALLBACK` with `provider_used=mailpit` and a sanitized `fallback_reason`. Neither capture sets `email_sent_at`. Failed primary attempts can be ambiguous and retain their reservation. Check the provider before retrying. A production error records `FAILED` with no Mailpit retry.

To return to test mode, pause optional jobs, restore `TEST_MODE=true`, clear the allowlist, set `WHATSAPP_MODE=simulator`, disable all three automation flags and recreate the API. The scheduled n8n Telegram channel is separate. Unpublish it as well if all internal alerts must stop.
