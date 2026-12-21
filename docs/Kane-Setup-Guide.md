# Kanè pilot: setup guide for Python

The code is built and tested (see `app/README.md` and `e2e-results.md`). Kanè runs on a Raspberry Pi 5 at your home, with a Hetzner server as the fallback.
Going live needs some purchases and sign-ups that only you can do, because they are in your name, take your ID or card, or accept terms.
This guide puts them on real dates so the pilot can start on **Thursday, December 24, 2026**.

Two rules for every step:

- **Never paste a secret into a chat** (tokens, keys, passwords). You type them straight into the settings file on the Pi.
- Pages and prices below are what these services showed as of mid-2026. If a screen looks different, follow the page's own wording.

## What it costs (pilot: 20 sellers, Dec 24 to Jan 7)

| Item | About |
|---|---|
| Raspberry Pi 5 (4 GB), SSD kit, power supply, cooler, case, USB-to-SSD adapter, cable (one time) | About $230 to $245, plus $60 to $90 if you add a small UPS (rough prices, Dec 17, 2026) |
| Hetzner Storage Box BX11 for nightly backups | €3.20 a month before VAT |
| Cloudflare Tunnel (the HTTPS address, no router ports opened) | Free |
| A domain or subdomain on Cloudflare | €0 if you own one, about €1 a month if not |
| Fallback only: Hetzner server CX23 | €5.99 a month (or €9.99 for the CPX12 if the CX23 is out of stock), only if you use it |
| Claude API (Haiku 5.5, Sonnet 5.5 only when unsure) | $1 to $5 for the whole pilot |
| WhatsApp replies | First 1,000 a month free, then about $0.0113 each: roughly $20 to $40 for the pilot in confirm mode |
| AssemblyAI voice notes (optional) | Under $1 |
| Haitian SIM card for the Kanè number | Local price |
| **Total** | **About $25 to $55** for the pilot's running costs, plus the Pi hardware once |

## The schedule

| Date | What you do | About how long |
|---|---|---|
| **Fri, Dec 18** | Steps 1, 2, 3 and 4: Meta Business account and verification, the phone number, Anthropic key, order the Pi hardware, Cloudflare and Hetzner accounts | 1 to 2 hours |
| **Sat, Dec 19 – Sun, Dec 20** | Step 5: the WhatsApp app at Meta, the number, the permanent token | 1 hour |
| **Mon, Dec 21** | Step 6: set up the Raspberry Pi and connect the webhook | 2 hours |
| **Tue, Dec 22** | Step 7: test with your own phone; run the accuracy check | 30 minutes |
| **Wed, Dec 23** | Step 8: Kreyòl review done, 20 sellers' numbers added, switch to live | 30 minutes |
| **Thu, Dec 24** | Pilot starts: sellers write "Bonjou" to the Kanè number | |
| **Dec 24 – Jan 6** | Daily 10-minute check of the parse-error list (Step 9) | 10 min a day |
| **Thu, Jan 7, 2027** | Review: who kept logging, accuracy, cost, what sellers asked for | |

Meta's business verification is the only step with a wait you don't control (often a few days).
Start it first on December 18. The pilot can still start without it: Kanè only answers sellers who write
first, which an unverified account is allowed to do in small numbers.

The Pi hardware has to arrive by Monday, December 21. If it can't, use the Hetzner fallback in Step 6 for the
pilot start and move to the Pi later: the backup moves the data across (`deploy/raspberry-pi/README.md`).

---

## Step 1. Meta Business account and verification (Fri, Dec 18)

1. Go to **business.facebook.com** and create a business portfolio under the company name Kanè
   will run under. Use a work email you check.
2. Open **Business settings > Security center** (or **Business info**) and start **business verification**.
   Have the company registration document and a utility bill or bank statement with the same name and address ready.
3. Write down the date you submitted it.

## Step 2. A phone number for Kanè (Fri, Dec 18)

1. Buy a **Haitian SIM** (Digicel or Natcom), so sellers see a local number, or use any number you control.
2. The number **must not be registered on the WhatsApp or WhatsApp Business app**. If it is, delete that
   WhatsApp account first (in the app: Settings > Account > Delete account).
3. Keep the SIM in a phone that can receive an SMS or call: Meta sends a code to it once in Step 5.

## Step 3. Anthropic API key (Fri, Dec 18)

1. Go to **console.anthropic.com**, create an account (this is separate from your claude.ai login).
2. **Settings > Billing**: add a card and buy **$10** of credit. That covers the pilot several times over.
3. **Settings > Limits**: set a monthly spend limit of **$20**, so a bug can never run up a bill.
4. **API keys > Create key**, name it `kane-pilot`. Copy it once into a password manager. You'll type it into the Pi's settings file in Step 6.

## Step 4. The Pi, Cloudflare and backups account (Fri, Dec 18)

1. **GitHub**: done. The code is in your repository `JeanViaunel/kane` on the `main` branch. GitHub listed it as
   **public** on December 21, 2026. If it should be private: repository **Settings > General > Danger Zone >
   Change repository visibility**. The Pi's deploy key works either way.
2. **Order the Pi hardware**: the list with rough prices is at the top of `deploy/raspberry-pi/README.md`
   (Raspberry Pi 5 4 GB, the 256 GB SSD kit, the official 27 W power supply, Active Cooler, a case that fits the
   M.2 HAT+, a USB-to-M.2 adapter, an Ethernet cable, and if you like a small UPS).
3. **Cloudflare**: create a free account and add your domain, then change the domain's nameservers to the two
   Cloudflare gives you (at the shop where you bought the domain). Kanè will live at an address like
   `kane.yourdomain.com`; a subdomain of a domain you already own is enough.
4. **Hetzner**: create an account at **console.hetzner.com** (it asks for ID and a card). It's for the Storage Box
   that holds the nightly backups, and for the fallback server if you ever need it. Don't order anything yet.
5. Make an SSH key on your computer if you don't have one: `ssh-keygen -t ed25519`.

## Step 5. WhatsApp at Meta (Sat, Dec 19 – Sun, Dec 20)

1. Go to **developers.facebook.com > My Apps > Create app**. Pick **Business** (or "Connect with customers through WhatsApp"),
   name it `Kanè`, and link it to the business portfolio from Step 1.
2. In the app, add the **WhatsApp** product. Meta creates a WhatsApp Business Account and a test number.
3. **WhatsApp > API Setup > Add phone number**: enter the Kanè number from Step 2.
   - Display name: `Kanè` (Meta reviews it; it shows to sellers).
   - Category: "Finance" or "Other".
   - Verify with the SMS or call code.
4. If Meta asks for a **payment method** on the WhatsApp account, add one, so replies beyond the free 1,000 a month aren't blocked.
5. **Permanent token** (the test token expires in 24 hours):
   1. **business.facebook.com > Business settings > Users > System users > Add**, name `kane-server`, role **Admin**.
   2. **Assign assets**: the `Kanè` app (full control) and the WhatsApp account (full control).
   3. **Generate token** for the `Kanè` app, expiry **Never**, permissions `whatsapp_business_messaging` and `whatsapp_business_management`.
   4. Save it in your password manager.
6. Note three values from **WhatsApp > API Setup** and **App settings > Basic**:
   - **Phone number ID** (a long number, not the phone number itself)
   - **App secret** (click Show)
   - **Graph API version** shown on the API Setup page (for example `v23.0`)

## Step 6. Set up the Pi and connect the webhook (Mon, Dec 21)

Follow `deploy/raspberry-pi/README.md` in the repository, sections 1 to 6. In short:

1. Put Raspberry Pi OS Lite (64-bit) on the SSD with Raspberry Pi Imager, with SSH and your key turned on,
   assemble the Pi with no SD card, and log in with `ssh <your-username>@kane.local`.
2. Give the Pi a read-only deploy key on GitHub, clone the code to `/opt/kane/app`, and run
   `sudo /opt/kane/app/deploy/raspberry-pi/pi-setup.sh` (updates, Docker, firewall, automatic security updates).
3. In Cloudflare, create a tunnel named `kane` whose public hostname `kane.yourdomain.com` points to `caddy:80`,
   and copy its token.
4. Run `make-env.sh raspberry-pi kane.yourdomain.com`, then fill `/opt/kane/.env` with `nano`:

   | Setting | Value |
   |---|---|
   | `TUNNEL_TOKEN` | The Cloudflare Tunnel token from 6.3 |
   | `WHATSAPP_APP_SECRET` | App secret from Step 5.6 |
   | `WHATSAPP_ACCESS_TOKEN` | Permanent token from Step 5.5 |
   | `WHATSAPP_PHONE_NUMBER_ID` | Phone number ID from Step 5.6 |
   | `ALLOWED_NUMBERS` | Your own WhatsApp number for now, like `+886912345678`. Empty lets nobody in; `*` lets everyone in |
   | `ANTHROPIC_API_KEY` | Key from Step 3 |
   | `ASSEMBLYAI_API_KEY` | Leave empty (voice notes then get "please type it"), or an AssemblyAI key |

   Leave `WHATSAPP_SEND_MODE` as `log` for now: Kanè stores replies but sends nothing yet.
   Fill `WHATSAPP_APP_SECRET` before you connect the webhook: without it Kanè refuses every call from Meta (401),
   in `log` mode too. `APP_SECRET` is written by `make-env.sh`; Kanè does not start without it.
   `make-env.sh` prints the **verify token**; keep it for 6.6.
5. Start it: `cd /opt/kane/app/deploy/raspberry-pi && docker compose --env-file /opt/kane/.env up -d --build`.
   Then open `https://kane.yourdomain.com/healthz`. It should say `{"ok": true}`.
6. At Meta: **WhatsApp > Configuration > Webhook > Edit**:
   - Callback URL: `https://kane.yourdomain.com/webhooks/whatsapp`
   - Verify token: the value `make-env.sh` printed (also in `/opt/kane/.env`)
   - Click **Verify and save**, then **Manage** and subscribe to the **messages** field.
     If it fails with an error 403, turn off Cloudflare's **Bot Fight Mode** (section 5 of the Pi guide).
7. **App settings > Basic**: Privacy policy URL `https://kane.yourdomain.com/privacy`.
   Then switch the app from **Development** to **Live** at the top of the app dashboard.
8. Order a **Storage Box BX11** and run `sudo setup-backups.sh u123456` (section 6 of the Pi guide).
   Save the backup password it prints.

**Fallback: a Hetzner server instead of the Pi.** If the Pi isn't ready, or is down for long, follow
`deploy/hetzner/README.md`: order a **CX23** (Nuremberg or Helsinki, €5.99 a month) or the **CPX12** in Helsinki
(€9.99) if the CX23 isn't offered, paste `deploy/hetzner/cloud-init.yaml` as its cloud config, point an A record
at it, and run `make-env.sh hetzner kane.yourdomain.com`. Everything else in Steps 6 to 9 is the same, with
`deploy/hetzner` in place of `deploy/raspberry-pi` in the commands.

## Step 7. Test with your own phone (Tue, Dec 22)

1. On the Pi, set `WHATSAPP_SEND_MODE=live` in `/opt/kane/.env`, then run
   `cd /opt/kane/app/deploy/raspberry-pi && docker compose --env-file /opt/kane/.env up -d`.
2. From your own WhatsApp, write **Bonjou** to the Kanè number. Go through sign-up, then try:
   `2 diri 1 lwil 100`, `Jan pran 2 diri 60 a kredi`, `kiyès ki dwe m?`, `voye rapèl pou Jan`, `VOYE DONE M`, `STOP`, `START`.
3. To see the daily summary, set your summary time a few minutes ahead: write `voye rezime a a 8è` (or whatever time is next).
4. Run the accuracy check with the real key from a computer with the code:
   `PARSER_MODE=claude ANTHROPIC_API_KEY=... python scripts/eval_parser.py`. Aim for 54 or more of 60 fully right.
5. Try the seller tools (next section): `m achte 1 sak diri 1600`, answer how many mamit are in a sack,
   then `benefis jodi a`, `m dwe Madan Jak 500`, `ki moun m dwe`, `m nan yon sol`, `pa gen mache jodi a`, `FÈY PRÈ`.
6. Finish with `EFASE TOUT`, `EFASE`, `WI EFASE` to check that deleting works, then sign up again.

## Step 8. Ready for sellers (Wed, Dec 23)

1. **Kreyòl review**: a native speaker reads every reply in `app/kane/catalog.py` (the first text in each pair)
   and the expected answers in `app/tests/data/kreyol_samples.jsonl`, and marks anything that sounds wrong. I'll apply the fixes.
2. **How sellers join**: set `SIGNUP_MODE=invite` and fill `WHATSAPP_DISPLAY_NUMBER` and `TELEGRAM_BOT_USERNAME` in
   `/opt/kane/.env`, then restart. Make one invite code per place or per person who signs sellers up (see
   "Watching the pilot" below). Sellers type the code in their first message, or open the code's link, which fills
   it in for them. Numbers in `ALLOWED_NUMBERS` still get in without a code, so you can keep your own there.
3. **Consent**: whoever signs a seller up explains, in Kreyòl, that Kanè keeps their sales to show them totals,
   that they can get a copy or delete everything anytime, and that the training question is optional.

## The seller tools

Six tools sit on top of the sales notebook. Sellers write them in plain Kreyòl, like the sales. The tables they use
come with migration `007_seller_tools.sql`, which runs by itself when Kanè starts. `EDE M` lists them.

| Tool | What the seller writes | What Kanè does |
|---|---|---|
| Profit per sack | `m achte 1 sak diri 1600`, then `benefis jodi a` / `benefis semèn sa` | Saves the purchase, asks once how many mamit (or pieces) are in a sack, then gives profit and margin. Sales whose cost it doesn't know are named, not guessed. `anile dènye acha a` cancels a purchase. |
| Price memory | the next `m achte 1 sak diri 2000`, or `konbyen m te achte diri` | Says the price went up or down and by how much since the last sack, the cost per mamit, and the sale price that keeps the same margin (if she told Kanè her price, like `pri diri a se 50`). |
| Supplier debts | `m achte ... m bay 1000 nan men Madan Jak`, `m dwe Madan Jak 500`, `m bay Madan Jak 300`, `m fin peye Madan Jak`, `ki moun m dwe` | Keeps what she owes each supplier, with part payments and money paid ahead. Customers can now pay part of a total too: `Jan peye 500 sou 1000`. |
| Sòl | `m nan yon sòl 250 chak jou 20 moun nimewo 5` (or `m nan yon sòl` and answer 4 questions), `m peye sòl`, `m touche sòl`, `sòl mwen` | Tracks rounds paid and behind, and her turn date and payout. At 07:00 Haiti time on a round day she gets one reminder (not the day she set it up, not after STOP, not in quiet hours or outside the WhatsApp 24-hour window). The evening summary says when tomorrow is a sòl day. |
| Loan record page | `FÈY PRÈ`, then `WI`; `FÈMEN FÈY PRÈ` | After she agrees, a link valid 30 days to a page she can show a microlender: sales, market days, average per market day, stock bought, estimated profit, credit given and repaid, suppliers and sòl paid, month by month for 3 months and this month. No customer or supplier names, no phone number. The page says the figures are hers and not audited, and warns when there are fewer than 14 days of records. Only a hash of the link is stored; a new page or FÈMEN closes the old link. |
| Market-closed days | `pa gen mache jodi a`, `mache pa t fèt yè paske lapli`, `mache a te fèt yè` | Marks the day closed. Closed days are left out of the averages, shown as closed on the report chart, and the evening summary doesn't compare a closed day with the day before. |

The report page (RAPÒ) gains a profit card once she logs purchases, a card for what she owes suppliers, and her sòl
with one dot per round. The new replies need the same native-speaker check as the rest (Step 8).

## Step 9. Watching the pilot (Dec 24, 2026 – Jan 6, 2027)

**Set up once (Wed, Dec 23):**

1. **Your ops chat.** Send `/id` to the Kanè bot on Telegram from your own account. Put the number it answers in
   `OPS_TELEGRAM_CHAT_ID` and restart. From then on that chat gets the daily summary and the alerts, and the
   commands below work only there.
2. **A check from outside (optional, free).** On healthchecks.io, add a check with a 5-minute period and a 15-minute
   grace time, set it to alert your email or Telegram, and put its ping URL in `HEARTBEAT_URL`. If the Pi, the
   internet at home or Kanè itself stops, the pings stop and Healthchecks tells you. Kanè can't report its own
   death, so this is the alert that covers a power cut.
3. **A second lock on the admin page (optional).** In Cloudflare Zero Trust, add an Access application for
   `kane.yourdomain.com/admin*` that allows only your email. The page already needs a one-time sign-in link; this
   adds an email check in front of it. On the Hetzner server, which has no Cloudflare in front, set
   `KANE_ADMIN_IPS` in `/opt/kane/.env` to the addresses allowed to open `/admin` (for example your home address,
   as `203.0.113.7/32`); everyone else gets 404 there.

**What you get:**

- **📊 Daily summary** in the ops chat at 08:00 Taiwan time (about 19:00 in Haiti), for today in Haiti so far
  against the same hours the day before: sellers, active sellers, messages, sales, how many are still active a
  week after joining, reports opened, cost, and a health line. A seller counts as active on a day they sent any message.
- **🔴 Alerts**, and a **🟢** message when the problem goes away: failed background jobs, model errors, messages
  waiting more than 15 minutes, replies or voice notes failing, spend past the daily budget (`DAILY_LLM_BUDGET_USD`,
  1 USD unless you change it) or the daily cap, and no seller message for 6 hours in the Haiti afternoon although
  sellers wrote that week (usually the webhook or the tunnel).
- The daily summary ends with **🔖 Running code** and the commit the server was started from. If it does not match
  the newest commit on `main`, run `update.sh`.
- **The admin page** at `https://kane.yourdomain.com/admin`: today's numbers, 30-day charts, health, the seller list
  with pause and block, invite codes, and the switches. Send `/admin` in the ops chat for a sign-in link; it works
  once, for 10 minutes, and the sign-in lasts 12 hours. Without the ops chat, on the server:
  `docker compose --env-file /opt/kane/.env exec app python -m kane.admin_link`. The page shows names, masked numbers and counts, never what sellers wrote.

**Commands in the ops chat:**

| Command | What it does |
|---|---|
| `/stats` | the daily summary, now |
| `/admin` | a sign-in link for the admin page |
| `/invite Mache Kafou 20 14` | a new invite code for Mache Kafou, 20 uses, valid 14 days (both numbers optional) |
| `/codes` | every code, how many joined with it and its state |
| `/endcode MACHE-KAFOU-7Q4X2M` | stop a code |
| `/mode invite` | who can sign up: `allowlist`, `invite`, or `open 20` (anyone, at most 20 new a day) |
| `/rules on` | everyone on the built-in rules parser, no model calls (also switches on by itself past `DAILY_SPEND_CAP_USD`) |
| `/hold on` | Kanè keeps reading but sends nothing to sellers; held replies are never sent later |

**Pausing or blocking a seller** is on the admin page. A paused seller is told once a day that Kanè is paused for
them; their messages are kept, and STOP, VOYE DONE M and EFASE TOUT still work. A blocked seller's messages are
ignored and not stored.

**New sellers** who haven't logged a sale 3 hours after signing up get one reminder, outside quiet hours. After a
seller's third day with sales, their evening summary ends with a one-time tip about RAPÒ.

**For the parser review**, the database views still work. On the Pi, open the database with
`cd /opt/kane/app/deploy/raspberry-pi && docker compose --env-file /opt/kane/.env exec db psql -U kane kane` and run:

```sql
select * from v_parse_review limit 50;       -- messages Kanè wasn't sure about
select * from v_daily_cost;                    -- spend per day
select * from job_failures order by created_at desc limit 20;
```

Send me the patterns (new product names, spellings, number words) and I'll add them as aliases.

**Putting new code live.** `/opt/kane/app/deploy/common/update.sh` pulls `main`, rebuilds, applies new database
changes, waits for Kanè to report healthy, and then checks from the outside that each kind of link Kanè sends
(webhook, data link, loan page, admin sign-in, privacy page) gets through the proxy. If that last check fails it
says which address failed. Before you run it, look at the **Actions** tab of the repository on GitHub: the tests
run there at every push, and a red mark means the code should not go live.

**Backups and what "delete everything" means.** The Storage Box keeps 14 daily, 8 weekly and 6 monthly copies,
so a notebook a seller deleted stays in old copies for up to about 190 days; Kanè tells her that number when she
deletes and on the privacy page. To shorten it, change `KEEP_DAILY`, `KEEP_WEEKLY` and `KEEP_MONTHLY` in
`/opt/kane/backup.env` and set `BACKUP_RETENTION_DAYS` in `/opt/kane/.env` to the same number of days (for a
7-day promise: `KEEP_DAILY=7`, the other two `0`, `BACKUP_RETENTION_DAYS=7`). `restore.sh` deletes again every
notebook that was deleted after the copy it restores was made.

**Restore drill (do it once before the pilot, and after any change to the backup scripts).**

1. `sudo systemctl start kane-backup`, then `journalctl -u kane-backup -n 20`: the run ends without an error.
2. From a test phone that is on `ALLOWED_NUMBERS`: sign up, send `2 diri 60`, run the backup again, then send
   `EFASE TOUT`, `EFASE`, `WI EFASE`.
3. `sudo /opt/kane/app/deploy/common/restore.sh latest`, type RESTORE. It stops the app, restores the newest
   copy from the Storage Box, deletes again what was deleted since, and starts the app.
4. Check: your own notebook is as it was, and the test phone's notebook is **not** back
   (`docker compose --env-file /opt/kane/.env exec app python -m kane.redelete --list` shows the deletion).

The same sequence runs as an automated test against a real Postgres and a real restic repository
(`tests/test_backup_restore.py`). It has not been run on the server itself yet.

## What to send me when you're done

Not secrets. Just:

- "Steps 1 to 6 done", whether it runs on the Pi or the Hetzner fallback, and the Kanè address (like `https://kane.yourdomain.com`).
- Who will do the Kreyòl review, and when.
