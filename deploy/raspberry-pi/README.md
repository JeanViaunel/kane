# Kanè on a Raspberry Pi 5 at home

Written December 17, 2026. Prices are rough one-time costs in US dollars from the makers' list prices
and common shops on that date; memory prices rose in 2026, so check before you buy.

One Raspberry Pi 5 runs everything: the Kanè app (which also sends the 7 PM summaries), the Postgres
database, Caddy, and a Cloudflare Tunnel. The tunnel is how Meta reaches the WhatsApp webhook over
HTTPS: the Pi makes an outgoing connection to Cloudflare, so **no port is opened on your router** and
your home address stays hidden. The Pi runs from an NVMe SSD, not an SD card, because a database
wears SD cards out. Every night an encrypted copy of the database goes to a Hetzner Storage Box, so a
lost or broken Pi doesn't lose the sellers' data.

If the home internet or power is out, Kanè is out too. A small UPS covers short power cuts. For
anything longer, the same code runs on a Hetzner server (`deploy/hetzner/README.md`), and a backup
restores there.

## What to buy (one time)

| Item | Notes | Rough cost |
|---|---|---|
| Raspberry Pi 5, **4 GB** | Plenty for Kanè. The 8 GB board (about $175) works too but isn't needed. | about $110 |
| Raspberry Pi **SSD Kit, 256 GB** | The M.2 HAT+ and a 256 GB NVMe SSD together | about $77 |
| Official 27 W USB-C power supply | The Pi 5 needs this one; phone chargers cause random restarts | about $12 |
| Active Cooler | Clips onto the Pi; keeps it from slowing down when hot | about $5 |
| Case with room for the M.2 HAT+ | Check that the listing says it fits the HAT+ and the cooler | about $10 to $20 |
| USB to M.2 NVMe adapter | To put the system on the SSD from your computer | about $12 to $15 |
| Ethernet cable | Steadier than Wi-Fi | about $5 |
| **Total** | | **about $230 to $245** |
| Optional: small UPS | Keeps the Pi **and the router** on through short power cuts | about $60 to $90 |

Running costs each month: the Storage Box BX11 is **€3.20**, the Cloudflare Tunnel is free, and the Pi
uses about 5 watts, well under $1 of electricity. A domain is €0 if you already own one.

## Before you start

- A Cloudflare account (free plan) with your domain using Cloudflare's nameservers. Signing up and
  moving the domain's nameservers are yours to do.
- A Hetzner account for the Storage Box (step 6). Sign-up asks for ID and a card; that's yours to do.
- An SSH key on your computer. If you don't have one: `ssh-keygen -t ed25519`.
- Raspberry Pi Imager on your computer (raspberrypi.com/software).

## 1. Put the system on the SSD (15 minutes)

1. Put the SSD in the USB adapter and plug it into your computer.
2. Raspberry Pi Imager: device **Raspberry Pi 5**, system **Raspberry Pi OS Lite (64-bit)**, storage
   **the SSD** (check the size, so you don't erase another drive).
3. When Imager offers to customise the system, set: hostname `kane`, your username and a password,
   your time zone, and under **Services** turn on **SSH** with **public-key authentication only**,
   pasting your `~/.ssh/id_ed25519.pub`. Skip Wi-Fi if you'll use the cable.
4. Write, then unplug the SSD.

## 2. Put the Pi together (15 minutes)

Fit the Active Cooler, then the M.2 HAT+ with the SSD (its flat cable goes into the Pi's PCIe slot),
then the case. Connect the Ethernet cable and the power supply. Leave the SD card slot empty.

A Pi 5 starts from the SSD when no SD card is in. If it doesn't (the green light blinks and nothing
answers in step 3), the Pi's boot firmware is old: write Raspberry Pi OS Lite to any SD card, start
the Pi from it once, run `sudo rpi-eeprom-update -a && sudo reboot`, then `sudo raspi-config` >
**Advanced Options > Boot Order > NVMe/USB Boot**, power off, take the SD card out and start again.

## 3. First login and the setup script (20 minutes)

From your computer:

```bash
ssh <your-username>@kane.local
```

Then on the Pi:

```bash
sudo apt update && sudo apt install -y git
sudo install -d -o "$USER" -g "$USER" /opt/kane
```

The repository is private, so the Pi gets its own read-only key:

```bash
ssh-keygen -t ed25519 -N "" -f ~/.ssh/github_kane
cat ~/.ssh/github_kane.pub
```

On GitHub: `JeanViaunel/kane` > **Settings > Deploy keys > Add deploy key**, paste that line,
leave **Allow write access** unticked. Then on the Pi:

```bash
cat >> ~/.ssh/config <<'CFG'
Host github.com
  IdentityFile ~/.ssh/github_kane
  IdentitiesOnly yes
CFG
git clone git@github.com:JeanViaunel/kane.git /opt/kane/app
sudo /opt/kane/app/deploy/raspberry-pi/pi-setup.sh
```

`pi-setup.sh` refuses to go on if the Pi isn't running from the SSD. It installs all updates, Docker,
restic and the firewall; allows SSH only from your home network and only with your key; turns on
fail2ban, automatic security updates (with a restart at 08:00 UTC, 3 AM in Haiti, when one needs it)
and the hardware watchdog. Log out and back in when it finishes.

## 4. The Cloudflare Tunnel (10 minutes)

1. Cloudflare dashboard > **Zero Trust** > **Networks > Tunnels** (some dashboards call it
   **Connectors**) > **Create a tunnel** > **Cloudflared**. Name it `kane`.
2. When it shows install commands, choose **Docker** and copy only the long token after `--token`.
   Don't run their command; Kanè starts cloudflared itself.
3. **Public hostname**: subdomain `kane`, your domain, service type **HTTP**, URL `caddy:80`. Save.

Cloudflare adds the DNS record for `kane.yourdomain.com` by itself.

## 5. Settings, secrets and start (15 minutes)

```bash
/opt/kane/app/deploy/common/make-env.sh raspberry-pi kane.yourdomain.com
nano /opt/kane/.env
```

`make-env.sh` writes `/opt/kane/.env` with fresh random passwords and prints the WhatsApp verify token.
In `nano`, paste the tunnel token after `TUNNEL_TOKEN=`, and fill the other empty lines with the values
from the main setup guide (Meta app secret, access token, phone number ID, Anthropic key, allowed
numbers). Type secrets only here, never in a chat. Leave `WHATSAPP_SEND_MODE=log` until your own test works.

```bash
cd /opt/kane/app/deploy/raspberry-pi
docker compose --env-file /opt/kane/.env up -d --build
```

The first start builds the app, which takes a few minutes on the Pi. Then open
`https://kane.yourdomain.com/healthz` in a browser: it should say `{"ok": true}`. If it doesn't, look at
`docker compose --env-file /opt/kane/.env logs --tail 50`, and check that the tunnel shows **Healthy**
in Cloudflare.

The addresses to give Meta:

- Webhook callback URL: `https://kane.yourdomain.com/webhooks/whatsapp`
- Privacy policy URL: `https://kane.yourdomain.com/privacy`

If Meta's **Verify and save** fails with an error 403, Cloudflare's bot protection is stopping Meta:
Cloudflare dashboard > your domain > **Security > Bots**, turn **Bot Fight Mode** off, and try again.

Open to the internet: those two addresses, the seller links (`/r/...` data and report, `/p/...` loan page), the
health check, and `/admin`, which needs a one-time sign-in link. Everything else answers 404. Which paths are open
is in one file for both setups: `deploy/common/kane-routes.caddy`.

## 6. Backups (10 minutes)

1. Hetzner console > **Storage Boxes > Order**, **BX11** (€3.20 a month), Germany or Finland.
2. Open the Storage Box, turn on **SSH support**, set a password, and note the username (like `u123456`).
3. On the Pi:

   ```bash
   sudo /opt/kane/app/deploy/common/setup-backups.sh u123456
   ```

   It asks for the Storage Box password once, sets up an encrypted backup there (restic), runs the first
   backup, and switches on a nightly backup at 06:30 UTC (1:30 AM in Haiti).
4. It prints a **backup password**. Save it in your password manager: without it, the backups can't be read.

The Pi also keeps the last 3 nightly copies in `/var/backups/kane`. The Storage Box keeps 14 daily,
8 weekly and 6 monthly copies.

That means a notebook a seller deleted stays in old copies for up to about 190 days. To change how long, see
"Backups and what delete everything means" in `docs/Kane-Setup-Guide.md`, which also has the restore drill.

## After a power cut

A Pi 5 starts by itself when power comes back, Docker starts Kanè, and the tunnel reconnects. Nothing
to do. If the Pi ever freezes, the hardware watchdog restarts it within a few minutes.

## Everyday commands

| To | Run |
|---|---|
| Put new code live | `/opt/kane/app/deploy/common/update.sh` |
| See the app's log | `cd /opt/kane/app/deploy/raspberry-pi && docker compose --env-file /opt/kane/.env logs -f app` |
| See the tunnel's log | same folder: `docker compose --env-file /opt/kane/.env logs -f cloudflared` |
| Open the database (daily checks, Step 9 of the main guide) | same folder: `docker compose --env-file /opt/kane/.env exec db psql -U kane kane` |
| Run a backup now | `sudo systemctl start kane-backup` |
| See when backups ran | `systemctl list-timers kane-backup` and `journalctl -u kane-backup` |
| Restore the newest local copy | `sudo /opt/kane/app/deploy/common/restore.sh` (type RESTORE to confirm) |
| Restore from the Storage Box | `sudo /opt/kane/app/deploy/common/restore.sh latest` |
| A sign-in link for the admin page | same folder as the log commands: `docker compose --env-file /opt/kane/.env exec app python -m kane.admin_link` |
| Check from the outside that every link works | `/opt/kane/app/deploy/common/smoke.sh` |
| Change a setting | `nano /opt/kane/.env`, then `docker compose --env-file /opt/kane/.env up -d` |
| Check the Pi's temperature | `vcgencmd measure_temp` (under 70 °C is fine) |

## Moving to Hetzner if the Pi is down for long

1. Set up a Hetzner server with `deploy/hetzner/README.md`, steps 1 to 4.
2. On it, put the backup password from your password manager into the password file:
   `sudo nano /opt/kane/restic-password`, paste, save, then `sudo chmod 600 /opt/kane/restic-password`.
3. Connect the **same** Storage Box: `sudo /opt/kane/app/deploy/common/setup-backups.sh u123456`.
4. Bring the data back: `sudo /opt/kane/app/deploy/common/restore.sh latest` (type RESTORE).
Keep the same address so Meta's settings stay as they are: in Cloudflare, delete the tunnel's public
hostname, then add an A record for `kane.yourdomain.com` pointing at the server, with the proxy turned
off (grey cloud), before step 1's Caddy start. Fill `/opt/kane/.env` on the server with the same Meta
and Anthropic values as on the Pi.

## If you're locked out

SSH works only from your home network. If it stops answering, connect a screen and keyboard to the Pi
(micro-HDMI) and log in there.
