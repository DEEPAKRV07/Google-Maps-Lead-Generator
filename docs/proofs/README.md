# Verification log

The checks below distinguish the offline refactor from two earlier live tests. Identifying details, credentials, message IDs and contact data are withheld.

## White-label refactor · 26 December 2026

**61 passed** with `python -m pytest -q`. The 53 existing cases and eight new cases cover profile loading, custom scoring and services, draft rendering, mocked model prompts, public branding, session handling, sanitized errors and document retrieval. This run used temporary databases and mocked external providers.

Both Compose configurations passed `config --quiet`. A network-isolated image booted with the public example and an empty database. The local deployment retained its configured identity. Browser checks at 360 and 1280 pixels used mock lead and status data. No outreach was sent during this refactor.

## Earlier sandbox integration · 10/10

A synthetic lead passed the filter and live Gemini qualification. Gmail SMTP returned `SENT`. A separate forced provider failure exercised the Mailpit fallback and verified the capture through its local API. WhatsApp Graph requests, HMAC verification, business-scoped identifiers and human handoff were simulated. One private Telegram test alert was sent. The temporary database was removed after the run.

## Controlled one-client test · 26 December 2026, 5:47:34 PM IST

1. A public business address and its domain's mail routing were checked. The reviewer received a Telegram draft. Three teammates received separate preview messages before approval.
2. After explicit approval, Gmail SMTP accepted one plain-text message for one client. No other recipient appeared on that message. Three separate team confirmations and separate owner copies followed. WhatsApp was excluded.
3. SQLite recorded one `SENT` attempt and `email_sent_at`. The duplicate guard returned `BLOCKED_DUPLICATE` on a read-only check. No follow-up was sent. SMTP acceptance does not establish inbox placement, opening or a reply.

## Telegram evidence

**1 · Review before approval.** The first alert shows the proposed outreach and its pre-send status. The later send is recorded separately in SQLite.

[![Redacted Telegram review showing the score, observed gaps and draft](telegram-alert-proof-1.png)](telegram-alert-proof-1.png)

**2 · High-fit notification.** This separate alert illustrates how the team receives a score, recommendation and pitch. Neither image is a client delivery receipt.

[![Redacted Telegram high-fit notification with recommendation and pitch](telegram-alert-proof-2.png)](telegram-alert-proof-2.png)

Both images are RGB PNGs. Solid masks cover identifying regions. Local checks verified unchanged pixels outside the masks and found only PNG header, image data and end chunks. OCR is a secondary check. Visually inspect both files before publication.
