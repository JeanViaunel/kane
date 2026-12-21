# Kanè (pilot)

Kanè is a sales notebook on WhatsApp for small traders in Haiti. A seller texts or sends a voice note
like `2 diri 1 lwil 100`; Kanè reads it, replies `Anrejistre ✓ 2 diri, 1 lwil = 100 goud`, and keeps the
record. Every evening the seller gets a summary. Kanè also keeps a credit list ("who owes me"), writes
reminders the seller can forward to a customer, gives a 24-hour link to download all the data, and
deletes everything on request.

This is the first version from the design spec (`../Kane-Design-Spec-v1.1.md`, §23.1):
pilot of 20 sellers from **Thursday, December 24, 2026**, review on **Thursday, January 7, 2027**.

## How it works

```
WhatsApp ──webhook──> FastAPI (/webhooks/whatsapp)
                         │  1. check Meta's signature, store the raw message (never changed)
                         │  2. Claude Haiku 5.5 reads it into JSON (Sonnet 5.5 if unsure; rules parser if the API is down)
                         │  3. resolve products, customers and currency; write sales and debts to Postgres
                         │  4. reply with what was recorded, or ask one short question
                         ▼
                      Postgres  <── scheduler (every minute): daily summaries, parse retries, resends
```

- **Totals always come from the database**, never from the model. The model only turns words into fields;
  every amount it returns must appear in the message, or it is dropped.
- **Small talk is the one exception to fixed texts** (`kane/smalltalk.py`, DeepSeek only): greetings and unclear messages get
  a short model-written reply in the seller's chosen language.
- **Guardrails**: off-topic, harmful, privacy and distress messages get a fixed text. Model replies with invented numbers,
  links, code or "I saved it" are dropped. Chat stops for the day after 5 refusals or 30 replies; messages over
  `MAX_MESSAGE_CHARS` are refused; past `DAILY_LLM_BUDGET_USD` the rules parser takes over. Test them after any prompt or
  model change: `python scripts/eval_guardrails.py --runs 3`.
- **The dollar rate** comes from the central bank (BRH) page every 3 hours, then ExchangeRate-API, then currency-api
  (`kane/rates.py`). A sale keeps the gourdes it was saved with.
- **The model sees the recent chat** (last 6 messages, 2 hours) so follow-ups like "e yè?" work; amounts still have to be in the
  new message. `scripts/eval_conversations.py` plays whole conversations with the real model in a test database.
- **Confirm mode for everyone** in the pilot: each sale gets a read-back reply.
- **Kanè never contacts customers.** Reminders are drafts sent to the seller to forward.
- **Daily summary only inside WhatsApp's 24-hour window** (no paid templates in this version), and none on a day with no sales.
- **Quiet hours** 21:30–06:30 Haiti time; summary time is clamped into the day.
- Escalation calls to Claude Sonnet 5.5 use the API's server-side `fallbacks` option, so a declined request
  is retried on a fallback model automatically.

## Code map

| Path | What it is |
|---|---|
| `kane/main.py` | Web server: webhook, health checks, data page, privacy page, scheduler loop |
| `kane/conversation.py` | The conversation: sign-up, sales, credit, corrections, questions, settings, delete |
| `kane/parser.py` | Claude parser (prompt, JSON schema, escalation, cost tracking, rules fallback) |
| `kane/rules_parser.py` | Deterministic Kreyòl parser: fallback and no-key development |
| `kane/ledger.py` | Recording sales, prices, customers and debts; product and name matching |
| `kane/questions.py` | Answers to "how much today", "who owes me", best sellers, reminders |
| `kane/summary.py` | Daily summary |
| `kane/export.py` | Signed 24-hour data links, data page, CSV, delete everything |
| `kane/catalog.py` | Every message Kanè sends, in Kreyòl and English (**needs a native speaker's review**) |
| `kane/whatsapp.py`, `kane/outbound.py` | WhatsApp Cloud API in and out; costs, quiet hours, 24-hour window |
| `kane/stt.py` | Voice notes through OpenAI (Kreyòl, French, English), or AssemblyAI or DeepSeek (optional) |
| `migrations/*.sql` | Database schema and seeded products (`python -m kane.migrate`) |
| `tests/` | Unit tests, conversation tests against Postgres, the Kreyòl sample set |
| `scripts/simulate.py` | Full local end-to-end run through signed webhooks |
| `scripts/eval_parser.py` | Accuracy of a parser on the Kreyòl sample set |
| `Dockerfile`, `deploy/raspberry-pi/` | Main deploy: a Raspberry Pi 5 at home (app, Postgres 16, Caddy, Cloudflare Tunnel for HTTPS with no router ports opened), Pi hardening, guide with the hardware to buy |
| `deploy/hetzner/` | Fallback deploy: one Hetzner server (Caddy gets the HTTPS certificate), cloud-init hardening |
| `deploy/common/` | Shared by both: settings file, updates, nightly encrypted backups to a Hetzner Storage Box, restore |

## Run it locally

Needs Python 3.13 and Postgres 16 with the `pg_trgm` extension available.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env            # then edit DATABASE_URL; leave WHATSAPP_SEND_MODE=log
export $(grep -v '^#' .env | xargs)
python -m kane.migrate
uvicorn kane.main:app --reload
```

To use DeepSeek instead of Claude, set `PARSER_MODE=deepseek` and `DEEPSEEK_API_KEY`.
Without any key, set `PARSER_MODE=rules` to use the built-in parser.

## Channels

WhatsApp is the main channel. Three more run the same conversation code (`kane/channels.py`):

| Channel | Turn it on | Notes |
|---|---|---|
| Test page, `/test` | `TEST_PAGE_ENABLED=true` | Home network only, no login. One shared test seller. |
| Telegram | `TELEGRAM_BOT_TOKEN`, `ALLOWED_TELEGRAM_IDS` | Polls, so it needs no public address. Run one copy per bot. Send `/id` to see your id. |
| SMS (Twilio) | `SMS_ENABLED=true`, `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM_NUMBER` | Polls, so it needs no public address. Shares the notebook with WhatsApp when the phone number is the same. Off unless `SMS_ENABLED=true`: sender numbers can be forged, so a number counts only after its owner sends back a one-time code, and deleting by SMS needs a new code each time. |

Replies go to the channel the message came from; the daily summary goes to the one the seller used last.

## Test it

```bash
createdb kane_test
export TEST_DATABASE_URL=postgresql://localhost/kane_test
pytest                                   # 44 tests: unit, conversations, Kreyòl samples
DATABASE_URL=postgresql://localhost/kane python scripts/simulate.py --report ../e2e-results.md
PARSER_MODE=claude ANTHROPIC_API_KEY=... python scripts/eval_parser.py     # real Claude on the 60 samples, about 1 US cent
```

## Before the first real seller

1. A Kreyòl speaker reviews `kane/catalog.py` (every reply) and `tests/data/kreyol_samples.jsonl` (the expected answers).
2. Run `scripts/eval_parser.py` with the real key; aim for 90% or more fully right.
3. Put the 20 sellers' numbers in `ALLOWED_NUMBERS`, so anyone else who finds the number gets a polite "not yet".

Deploying: see `docs/Kane-Setup-Guide.md` (Raspberry Pi first, Hetzner as the fallback).

## Data and privacy

- All seller tables cascade from `sellers`, so DELETE EVERYTHING removes every row in one statement;
  the audit log keeps only a hash of the phone number and row counts.
- Phone numbers are masked in logs.
- The data link is signed with `APP_SECRET` and expires after 24 hours.
- `/privacy` serves the privacy page Meta asks for when the app goes live.
