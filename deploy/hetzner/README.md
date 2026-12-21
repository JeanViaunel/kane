# Kanè on a Hetzner server

Written December 17, 2026. Prices are what Hetzner's site showed on that date, before VAT, and include the server's IPv4 address.

One small server runs everything: the Kanè app (which also sends the 7 PM summaries), the Postgres
database, and Caddy, which gets a free HTTPS certificate so Meta can reach the WhatsApp webhook.
Every night the database is copied to a Hetzner Storage Box, so a lost server doesn't lose the sellers' data.

## What to order and what it costs

| Item | Choice | Per month |
|---|---|---|
| Server | **CX23** (2 vCPU, 4 GB RAM, 40 GB disk, 20 TB traffic), location **Nuremberg** or **Helsinki**, image **Ubuntu 24.04** | **€5.99** |
| Backups | **Storage Box BX11** (1 TB), Germany or Finland | **€3.20** |
| Domain | A subdomain of a domain you already own (for example `kane.yourdomain.com`), or a new domain | €0 if you own one, about €1 a month if not |
| **Total** | | **About €9.19 a month** before VAT |

Germany is far from Haiti, but WhatsApp messages go through Meta first, so sellers won't notice the distance.
**If the CX23 can't be ordered.** On December 17, 2026, Hetzner's page marked the CX23 and the other
Cost-Optimized servers as "not available" for now; Hetzner adds stock back from time to time. If the console
won't let you pick it, order this instead. Everything else in this guide stays the same:

| Fallback | Specs | Per month |
|---|---|---|
| **CPX12** in **Helsinki** (Shared vCPU > Regular Performance) | 1 AMD vCPU, 2 GB RAM, 40 GB disk, 20 TB traffic | **€9.99** (€11.99 in Nuremberg or Falkenstein) |

With the Storage Box that's about **€13.19 a month**. One vCPU and 2 GB is plenty for 20 sellers; the setup also
adds 2 GB of swap so a code update can't run the server out of memory. Hetzner's even cheaper CPX02
(1 vCPU, 1 GB RAM, €5.49 in Helsinki) would be too tight for the app, the database and Caddy together.

If you'd rather keep the data in the US, Ashburn offers the CPX11 (2 vCPU, 2 GB RAM) at about €17.99 a month.
Hetzner raised prices twice in 2026, so check the order page.

Hetzner bills by the hour up to the monthly price. Deleting the server stops the charge.

## Before you start

- A Hetzner Cloud account (console.hetzner.com). Sign-up asks for ID and a card; that's yours to do.
- An SSH key on your computer. If you don't have one: `ssh-keygen -t ed25519`.
- Access to your domain's DNS settings.

## 1. Create the server (15 minutes)

1. Hetzner Cloud console > your project > **Add server**.
2. Location Nuremberg or Helsinki, image **Ubuntu 24.04**, type **Shared vCPU > Cost-Optimized > CX23**
   (or the fallback **Regular Performance > CPX12** in Helsinki if CX23 isn't offered).
3. **SSH keys**: add your public key (`~/.ssh/id_ed25519.pub`).
4. **Cloud config**: paste the whole of `deploy/hetzner/cloud-init.yaml` from the repository.
   It installs Docker, the firewall (only ports 22, 80 and 443 open), fail2ban and automatic
   security updates, creates the user `kane`, and turns off root and password logins.
5. Name it `kane` and click **Create & buy now**. Note the IPv4 address.
6. At your DNS provider, add an **A record**: `kane.yourdomain.com` pointing to that address.

Wait about 3 minutes for the setup to finish, then log in. Root login is off, so always use `kane`:

```bash
ssh kane@<server-ip>
```

## 2. Get the code onto the server (10 minutes)

The repository is private, so the server gets its own read-only key:

```bash
ssh-keygen -t ed25519 -N "" -f ~/.ssh/github_kane
cat ~/.ssh/github_kane.pub
```

On GitHub: `JeanViaunel/kane` > **Settings > Deploy keys > Add deploy key**, paste that line,
leave **Allow write access** unticked. Then on the server:

```bash
cat >> ~/.ssh/config <<'EOF'
Host github.com
  IdentityFile ~/.ssh/github_kane
  IdentitiesOnly yes
EOF
git clone git@github.com:JeanViaunel/kane.git /opt/kane/app
```

## 3. Settings and secrets (10 minutes)

```bash
/opt/kane/app/deploy/common/make-env.sh hetzner kane.yourdomain.com
nano /opt/kane/.env
```

`make-env.sh` writes `/opt/kane/.env` with fresh random passwords and prints the WhatsApp verify token.
In `nano`, fill the empty lines with the values from the main setup guide (Meta app secret, access token,
phone number ID, Anthropic key, allowed numbers). Type secrets only here, never in a chat.
Leave `WHATSAPP_SEND_MODE=log` until your own test works.

## 4. Start Kanè (5 minutes)

```bash
cd /opt/kane/app/deploy/hetzner
docker compose --env-file /opt/kane/.env up -d --build
```

The first start builds the app and gets the certificate. After a minute, open
`https://kane.yourdomain.com/healthz` in a browser: it should say `{"ok": true}`.
If it doesn't, look at `docker compose --env-file /opt/kane/.env logs --tail 50`.

The addresses to give Meta:

- Webhook callback URL: `https://kane.yourdomain.com/webhooks/whatsapp`
- Privacy policy URL: `https://kane.yourdomain.com/privacy`

Open to the internet: those two addresses, the seller links (`/r/...` data and report, `/p/...` loan page), the
health check, and `/admin`, which needs a one-time sign-in link. Everything else answers 404. Which paths are open
is in one file for both setups: `deploy/common/kane-routes.caddy`.

## 5. Backups (10 minutes)

1. Hetzner console > **Storage Boxes > Order**, BX11, same country as the server.
2. Open the Storage Box, turn on **SSH support**, set a password, and note the username (like `u123456`).
3. On the server:

   ```bash
   sudo /opt/kane/app/deploy/common/setup-backups.sh u123456
   ```

   It asks for the Storage Box password once, sets up an encrypted backup there, runs the first backup,
   and switches on a nightly backup at 06:30 UTC (1:30 AM in Haiti).
4. It prints a **backup password**. Save it in your password manager: without it, the backups can't be read.

The server also keeps the last 3 nightly copies in `/var/backups/kane`. The Storage Box keeps 14 daily,
8 weekly and 6 monthly copies.

That means a notebook a seller deleted stays in old copies for up to about 190 days. To change how long, see
"Backups and what delete everything means" in `docs/Kane-Setup-Guide.md`, which also has the restore drill.

## Everyday commands

| To | Run |
|---|---|
| Put new code live | `/opt/kane/app/deploy/common/update.sh` |
| See the app's log | `cd /opt/kane/app/deploy/hetzner && docker compose --env-file /opt/kane/.env logs -f app` |
| Open the database (daily checks, Step 9 of the main guide) | `docker compose --env-file /opt/kane/.env exec db psql -U kane kane` |
| Run a backup now | `sudo systemctl start kane-backup` |
| See when backups ran | `systemctl list-timers kane-backup` and `journalctl -u kane-backup` |
| Restore the newest local copy | `sudo /opt/kane/app/deploy/common/restore.sh` (type RESTORE to confirm) |
| Restore from the Storage Box | `sudo /opt/kane/app/deploy/common/restore.sh latest` |
| A sign-in link for the admin page | same folder as the log commands: `docker compose --env-file /opt/kane/.env exec app python -m kane.admin_link` |
| Check from the outside that every link works | `/opt/kane/app/deploy/common/smoke.sh` |
| Change a setting | `nano /opt/kane/.env`, then `docker compose --env-file /opt/kane/.env up -d` |

The server installs security updates by itself and restarts at 08:00 UTC (3 AM in Haiti) when an update needs it.
Kanè comes back up on its own after a restart.

## If you're locked out

Hetzner console > the server > **Console** opens a screen on the server without SSH.
Root has no password, so first use **Rescue > Reset root password** there.
