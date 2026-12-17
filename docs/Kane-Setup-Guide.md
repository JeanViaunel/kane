# Kanè pilot: setup guide for Python

The code is built and tested (see `app/README.md` and `e2e-results.md`). Going live needs six sign-ups that
only you can do, because they are in your name, take your ID or card, or accept terms.
This guide puts them on real dates so the pilot can start on **Thursday, December 24, 2026**.

Two rules for every step:

- **Never paste a secret into a chat** (tokens, keys, passwords). You type them straight into Render's dashboard.
- Pages and prices below are what these services showed as of mid-2026. If a screen looks different, follow the page's own wording.

## What it costs (pilot: 20 sellers, Dec 24 to Jan 7)

| Item | About |
|---|---|
| Render web service (Starter) + Postgres (Basic 256 MB) | $13 a month, billed by the day |
| Claude API (Haiku 5.5, Sonnet 5.5 only when unsure) | $1 to $5 for the whole pilot |
| WhatsApp replies | First 1,000 a month free, then about $0.0113 each: roughly $20 to $40 for the pilot in confirm mode |
| AssemblyAI voice notes (optional) | Under $1 |
| Haitian SIM card for the Kanè number | Local price |
| **Total** | **About $40 to $60** |

## The schedule

| Date | What you do | About how long |
|---|---|---|
| **Fri, Dec 18** | Steps 1, 2, 3 and 4: Meta Business account and verification, the phone number, Anthropic key, Render and GitHub | 1 to 2 hours |
| **Sat, Dec 19 – Sun, Dec 20** | Step 5: the WhatsApp app at Meta, the number, the permanent token | 1 hour |
| **Mon, Dec 21** | Step 6: deploy on Render and connect the webhook | 45 minutes |
| **Tue, Dec 22** | Step 7: test with your own phone; run the accuracy check | 30 minutes |
| **Wed, Dec 23** | Step 8: Kreyòl review done, 20 sellers' numbers added, switch to live | 30 minutes |
| **Thu, Dec 24** | Pilot starts: sellers write "Bonjou" to the Kanè number | |
| **Dec 24 – Jan 6** | Daily 10-minute check of the parse-error list (Step 9) | 10 min a day |
| **Thu, Jan 7, 2027** | Review: who kept logging, accuracy, cost, what sellers asked for | |

Meta's business verification is the only step with a wait you don't control (often a few days).
Start it first on December 18. The pilot can still start without it: Kanè only answers sellers who write
first, which an unverified account is allowed to do in small numbers.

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
4. **API keys > Create key**, name it `kane-pilot`. Copy it once into a password manager. You'll paste it into Render in Step 6.

## Step 4. Render and GitHub (Fri, Dec 18)

1. **GitHub**: Render deploys from a Git repository. Either create a **private** repository named `kane`
   and upload the contents of `/mnt/project-files/kane/app/`, or tell me to do it and name the account.
2. **Render**: go to **render.com**, sign up with GitHub, and add a card under **Billing**.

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

## Step 6. Deploy on Render and connect the webhook (Mon, Dec 21)

1. **Render > New > Blueprint**, pick the `kane` repository. Render reads `render.yaml` and proposes
   one web service (`kane`) and one database (`kane-db`). Click **Apply**.
2. When Render asks for the values marked "sync: false", type them in:

   | Render variable | Value |
   |---|---|
   | `PUBLIC_BASE_URL` | `https://kane.onrender.com` (the address Render shows for the service; fix it after the first deploy if different) |
   | `WHATSAPP_APP_SECRET` | App secret from Step 5.6 |
   | `WHATSAPP_ACCESS_TOKEN` | Permanent token from Step 5.5 |
   | `WHATSAPP_PHONE_NUMBER_ID` | Phone number ID from Step 5.6 |
   | `ALLOWED_NUMBERS` | Your own WhatsApp number for now, like `+886912345678` |
   | `ANTHROPIC_API_KEY` | Key from Step 3 |
   | `ASSEMBLYAI_API_KEY` | Leave empty (voice notes then get "please type it"), or an AssemblyAI key |

   Leave `WHATSAPP_SEND_MODE` as `log` for now: Kanè stores replies but sends nothing yet.
3. Wait for the deploy to finish, then open `https://<your-service>.onrender.com/healthz`. It should say `{"ok": true}`.
4. In Render, open the service's **Environment** tab and copy the generated `WHATSAPP_VERIFY_TOKEN`.
5. At Meta: **WhatsApp > Configuration > Webhook > Edit**:
   - Callback URL: `https://<your-service>.onrender.com/webhooks/whatsapp`
   - Verify token: the value from 6.4
   - Click **Verify and save**, then **Manage** and subscribe to the **messages** field.
6. **App settings > Basic**: Privacy policy URL `https://<your-service>.onrender.com/privacy`.
   Then switch the app from **Development** to **Live** at the top of the app dashboard.

## Step 7. Test with your own phone (Tue, Dec 22)

1. In Render, set `WHATSAPP_SEND_MODE` to `live` and save (Render redeploys).
2. From your own WhatsApp, write **Bonjou** to the Kanè number. Go through sign-up, then try:
   `2 diri 1 lwil 100`, `Jan pran 2 diri 60 a kredi`, `kiyès ki dwe m?`, `voye rapèl pou Jan`, `VOYE DONE M`, `STOP`, `START`.
3. To see the daily summary, set your summary time a few minutes ahead: write `voye rezime a a 8è` (or whatever time is next).
4. Run the accuracy check with the real key from a computer with the code:
   `PARSER_MODE=claude ANTHROPIC_API_KEY=... python scripts/eval_parser.py`. Aim for 54 or more of 60 fully right.
5. Finish with `EFASE TOUT`, `EFASE`, `WI EFASE` to check that deleting works, then sign up again.

## Step 8. Ready for sellers (Wed, Dec 23)

1. **Kreyòl review**: a native speaker reads every reply in `app/kane/catalog.py` (the first text in each pair)
   and the expected answers in `app/tests/data/kreyol_samples.jsonl`, and marks anything that sounds wrong. I'll apply the fixes.
2. **Seller list**: put the 20 sellers' numbers, with country code, in `ALLOWED_NUMBERS`, separated by commas.
3. **Consent**: whoever signs a seller up explains, in Kreyòl, that Kanè keeps their sales to show them totals,
   that they can get a copy or delete everything anytime, and that the training question is optional.

## Step 9. During the pilot (Dec 24, 2026 – Jan 6, 2027)

Each day, in the Render shell or any SQL client connected to `kane-db`:

```sql
select * from v_parse_review limit 50;       -- messages Kanè wasn't sure about
select * from v_daily_cost;                    -- spend per day
select * from job_failures order by created_at desc limit 20;
```

Send me the patterns (new product names, spellings, number words) and I'll add them as aliases.

## What to send me when you're done

Not secrets. Just:

- "Steps 1 to 6 done", and the service address (`https://….onrender.com`).
- Whether you want me to create the GitHub repository (and under which account), or you'll upload it yourself.
- Who will do the Kreyòl review, and when.
