# Kanè (pilot)

Kanè is a sales notebook in a chat for small traders in Haiti. It was designed for WhatsApp and runs the same
conversation on Telegram and SMS (see Channels). A seller texts or sends a voice note
like `2 diri 1 lwil 100`; Kanè reads it, replies `Anrejistre ✓ 2 diri, 1 lwil = 100 goud`, and keeps the
record. Every evening the seller gets a summary. Kanè also keeps a credit list ("who owes me"), writes
reminders the seller can forward to a customer, gives a 24-hour link to download all the data, and
deletes everything on request.

This is the first version from the design spec (`../Kane-Design-Spec-v1.1.md`, §23.1):
pilot of 20 sellers from **Thursday, December 24, 2026**, review on **Thursday, January 7, 2027**.

## How it works

```
WhatsApp ──webhook──> FastAPI (/webhooks/whatsapp)          Telegram, SMS: polled, then the same steps
                         │  1. check Meta's signature (always), store the raw message in its own transaction
                         │     and only then answer 200: a message is in the log before anything can go wrong
                         │  2. the model reads it into JSON with no database connection held
                         │     (Claude Haiku 5.5; Sonnet 5.5 if unsure; rules parser if the API is down)
                         │  3. one short transaction: resolve products, customers and currency; write sales and debts
                         │  4. reply with what was recorded, or ask one short question
                         ▼
                      Postgres  <── scheduler (every minute, each job on its own): daily summaries, retries of
                                    messages that failed (3 tries), resends of replies that failed (3 tries)
```

If step 2 or 3 fails, the message stays stored, the seller gets "Got it, I'll process it shortly", and the retry
job takes it from there (`kane/conversation.py`: `receive`, `process`, `retry_pending_parses`).

- **Totals always come from the database**, never from the model. The model only turns words into fields;
  every amount it returns must appear in the message, or it is dropped.
- **Small talk is the one exception to fixed texts** (`kane/smalltalk.py`, DeepSeek only): greetings and unclear messages get
  a short model-written reply in the seller's chosen language. Not on WhatsApp unless `SMALLTALK_ON_WHATSAPP=true`: its
  rules for business accounts do not allow open chat with a model.
- **Nothing a voice note says is saved before a typed yes.** It is read back first, an answer to Kanè's own question
  included. The read-back is what Kanè understood, one line per entry, not the words it heard (see "How a note is
  confirmed" below).
- **A note can hold several entries.** A sale, a credit sale, a purchase, a payment and a supplier debt in one note are
  split and saved one by one, and a part Kanè cannot read is quoted back with one question about that part.
- **Money is never recorded on a guess.** A payment under a name that is only close to one on record, or a cancel
  that could mean two sales, gets a question first.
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

## How a note is confirmed

A note is one message, typed or spoken, and it can report several things at once. For example:

> M vann 3 mamit diri, 150 goud chak. Tiandre pran yon kilo vyann a kredi pou 200 goud. Janèt achte 450 goud pwa
> a kredi, l ap peye jedi. Mwen achte 5 sak siman pou 10 mil goud nan men Joseph.

1. **Split.** The parser returns type `multi` with one entry per thing said (`kane/schema.py`: `Entry`, kinds sale,
   return, debt, purchase, debt_payment, supplier, unclear). The model does this when a key is set; the rules parser
   (`kane/notes.py`) does it otherwise. "150 goud chak" is kept as a unit price and multiplied by the database side
   (`schema.settle`), never by the model. A part that cannot be read becomes an `unclear` entry that keeps the
   seller's own words.
2. **Read back by meaning** (`kane/review.py`). Kanè answers with what it will write down, in the seller's language:

   ```
   Men sa m konprann:
   1. Vant: 3 mamit diri, 150 goud chak = 450 goud
   2. Tiandre pran a kredi: 1 kilo vyann = 200 goud
   3. Janèt pran a kredi: 1 pwa = 450 goud, l ap peye Jedi 31 desanm 2026
   4. Acha: 5 sak siman = 10,000 goud, nan men Joseph

   Reponn WI pou m anrejistre tout, NON pou m pa anrejistre anyen, oswa nimewo liy ki pa bon an.
   ```

   (The note was sent on Thursday, December 24, 2026, so "jedi" is the Thursday after.)

3. **One useful question at a time**, only where an entry cannot be saved as it stands, in this order: a part it
   did not understand (quoted, "write it another way, or PASE"), a price that could be each or for all (CHAK or TOUT),
   a credit with no name, an entry with no amount. The seller can answer PASE to leave a part out.
4. **A typed answer decides.** WI saves every line, NON saves nothing, and a line number lets the seller rewrite
   that line or answer RETIRE to drop it. A spoken yes never saves anything. Anything else she says changes the
   read-back or is handled beside it (see "While a read-back is open").
5. **Each entry is saved through the same code as a single message** (stock, customer balance, supplier debt), all
   under the note's own message, so a correction or a cancel still finds them. Follow-up questions an entry raises
   (same customer? which currency?) are asked one after the other, never dropped.

What goes where:

| The seller sends | Kanè does |
|---|---|
| A typed message with one entry | Saves it and answers with what it saved (as before) |
| A typed message with several entries | Reads them back by meaning, saves on WI |
| A voice note that records something | Reads it back by meaning, saves on a typed WI |
| A voice note that is a command or a question (cancel, settings, "how much today?") | Reads the heard words back ("Mwen tande: ..."), as before |
| A voice note that answers Kanè's open question | Reads the heard words back, as before |
| A voice note while the model is not answering (the backup rules reader took over) | Reads the heard words back and reads the note again on a typed WI; a long one (over 25 words) gets "send each sale, purchase or debt on its own" |

### While a read-back is open

The read-back is a draft the seller can keep talking to. Until she types WI or NON, nothing she sends throws it
away (`kane/review.py`: `answer`, `interrupted`, `put_back`):

| She sends | Kanè does |
|---|---|
| `retire liy 2`, `2 retire`, `retire Jan`, `retire lwil la` | Removes that line and shows the list again |
| `liy 3 se 500 goud`, `Jan se 90`, `non, Jan se 90 goud` | Gives that line the new amount |
| `liy 2: Jan pran 3 diri a kredi 90`, or the entry said again for the same person and product | Puts the new entry in the place of that line |
| `non, 1 galon lwil 1500` | Corrects the one line that has that product (two lines with it: the question is said again, nothing is guessed) |
| Another voice note, or a typed note with several entries | Adds its entries as new lines |
| One clear typed entry (`2 diri 60`) | Saves it at once, as always, then says the note is not saved yet and shows it again |
| A question or a command (`konbyen m fè jodi a?`) | Answers it, then shows the read-back again. If the answer opens a question of its own, the read-back waits behind it |
| A spoken change (`retire liy de`) | Reads the heard words back; a typed WI applies it to the read-back |
| Words Kanè cannot read | Says the open question again |

With a model, a correction in free words ("an reyalite Mari se 50") comes back as a `correction` that names the line
by its number, its person or its product (prompt rule 28) and is applied the same way. The model is shown the lines
of the read-back together with the open question (`conversation._open_question`).

### After a note is saved

- `retire l` after a note that saved several sales asks which one (the customer is named on each line). `anile dènye a`
  still cancels the last one without a question.
- A cancel or a fix that names the customer finds her sale: `anile vant Mari a`, `non, Jan se 90 goud`.

A day the customer promised to pay ("l ap peye jedi") is turned into a real date in the seller's time zone
(`ledger.due_date_from_hint`: a weekday means the next such day, never today) and stored on the debt
(`debt_entries.due_on`, migration 015). It is shown in the read-back and in the reply after saving; reminders do not
use it yet.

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
| `kane/notes.py` | Rules fallback that splits a note with several entries, and reads who, what, how much and when from each |
| `kane/review.py` | The read-back by meaning: one line per entry, one question at a time, save on a typed yes |
| `kane/whatsapp.py`, `kane/outbound.py`, `kane/sending.py` | WhatsApp Cloud API in and out; costs, quiet hours, 24-hour window; failed replies sent again, once each |
| `kane/telegram.py`, `kane/sms.py`, `kane/smscode.py` | Telegram and SMS (both polled); one-time codes for SMS numbers |
| `kane/masking.py` | Keeps known names and phone numbers out of what goes to the model provider |
| `kane/ops.py`, `kane/admin.py`, `kane/admin_link.py` | Alerts, the daily ops summary, the admin page and its sign-in link |
| `kane/redelete.py` | Deletes again, after a restore, every notebook a seller had deleted |
| `.github/workflows/tests.yml` | Runs the tests on GitHub at every push |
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
cp .env.example .env            # then edit DATABASE_URL, set KANE_DEV=true; leave WHATSAPP_SEND_MODE=log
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
pytest                                   # unit tests, conversations against Postgres, the Kreyòl samples, and two drills
                                         # (requests through Caddy; backup, delete, restore) that need caddy and restic
                                         # installed and are skipped without them
DATABASE_URL=postgresql://localhost/kane python scripts/simulate.py --report ../e2e-results.md
PARSER_MODE=claude ANTHROPIC_API_KEY=... python scripts/eval_parser.py     # real Claude on the 60 samples, about 1 US cent
```

## Before the first real seller

1. A Kreyòl speaker reviews `kane/catalog.py` (every reply) and `tests/data/kreyol_samples.jsonl` (the expected answers).
2. Run `scripts/eval_parser.py` with the real key; aim for 90% or more fully right.
3. Put the 20 sellers' numbers in `ALLOWED_NUMBERS`, so anyone else who finds the number gets a polite "not yet".
   An empty list lets nobody in; `*` lets everyone in.

Deploying: see `docs/Kane-Setup-Guide.md` (Raspberry Pi first, Hetzner as the fallback).

## Data and privacy

- All seller tables cascade from `sellers`, so DELETE EVERYTHING removes every row in one statement. The audit log
  keeps row counts and a keyed tag of the phone number (an HMAC with a key from `APP_SECRET`), not the number and
  not a plain hash of it.
- Backups keep a deleted notebook until they age out (`KEEP_*` in `/opt/kane/backup.env`; tell sellers the same
  number of days in `BACKUP_RETENTION_DAYS`). A restore deletes again everything sellers had deleted
  (`deploy/common/restore.sh`, `python -m kane.redelete`).
- Names already in a seller's notebook and phone numbers are replaced by stand-ins before text goes to the model
  provider (`MASK_NAMES`, `kane/masking.py`). A name written for the first time goes as written; `/privacy` says so.
- Phone numbers are masked in logs; link tokens are cut out of the proxy's access log.
- The data link is signed with `APP_SECRET`, expires after 24 hours, and stops working when a newer link is made
  or the notebook is deleted.
- The server refuses to start without an `APP_SECRET` of 32 characters or more (unless `KANE_DEV=true`), and
  refuses every webhook call without Meta's signature.
- `/privacy` serves the privacy page Meta asks for when the app goes live.
