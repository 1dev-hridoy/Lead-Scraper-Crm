# Lead CRM — scrape Google Maps, manage leads, message them on WhatsApp

A small self-contained web app (Python + [NiceGUI](https://nicegui.io/)).
One loop, three parts:

1. **Scrape** — by default **all sources at once**: Google Maps search
   ("pharmacy in Dhaka") in a headless browser, **OpenStreetMap**
   (free map data, no key), and **web search** (business websites found
   through DuckDuckGo, phone read off each site). Every business found
   is saved to the CRM with name, phone, website, category, address,
   rating and review count. A scrape is a **background job**: it runs in
   a worker thread, keeps going when you leave the Jobs page (the top
   bar shows it on every page, with a Stop button), and runs until you
   press **Stop**, the max results are hit, or the lists run out. If the
   app restarts mid-scrape, the job is marked stopped with a plain note
   instead of showing as "running" forever.
   The Source picker on the Jobs page can also run one source alone:
   `all` (default), `maps`, `osm`, `web`, `places` (official Google
   Places API — needs a key, saved on the Jobs page), or `demo` (fake
   leads for testing). One source failing never kills the job — the
   others still run and the log says which one failed.

   Facebook / Instagram are **not** sources: their pages cannot be read
   without signing in, and automated login scraping gets accounts
   banned. The official route for them is their own APIs, not scraping.
2. **CRM** — shared inbox (replies land in threads), contacts, a
   Kanban pipeline, broadcasts, automations (reply / tag / move leads
   on a reply, a new lead, or a keyword), analytics, and a leads table
   with search / status / niche filters and per-lead history. Same shop
   scraped twice is one lead (dedupe by normalized BD mobile number).
   Leads can be marked converted / closed / won't take it, and those
   marks show in the inbox and in analytics.
3. **WhatsApp** — send from the CRM through **WAHA** (default, your own
   WhatsApp via a self-hosted gateway, QR login inside the dashboard),
   the built-in **Baileys** gateway, or the official **Cloud API**.
   Messages go through an outbox with a **selectable gap** between
   sends (30s / 1m / 2m / 3m / 4m / 5m / **Random 30s–5min**) and a
   daily cap, and they **rotate through your message templates** so
   contacts in a row never get the identical text. Replies arrive on a
   webhook and mark the lead `replied`; STOP / opt-out words mark it
   `opted_out` and cancel its queued messages. The scrape form also has
   a **number type** filter: all numbers, mobile only, or **WhatsApp
   only** (each number is checked live through WAHA first — no message
   is sent for the check; a number that isn't on WhatsApp is skipped).

## Lead search by product type, per country

On the Scrape Jobs page, describe the **type of SaaS product** you sell
(for example "HRIS / HR software", "pharmacy software", "repair shop
software", "chat commerce", or any other SaaS in your own words), pick a
**country** and city, and press **Build search**. The app derives the
target business types, search keywords (including local-language words
for the country) and hot-lead signals for that product type. Everything
stays editable before scraping: keywords are one per line, and extra
areas can be listed one per line for a multi-area run.

Countries built in: Bangladesh (done in most depth), India, Pakistan,
Nepal, Sri Lanka, Malaysia, Indonesia, UAE, Saudi Arabia, United
States and United Kingdom. Each drives city suggestions, phone
country-code normalization/validation and local keywords.

Sources: Google Maps (with latitude/longitude and opening hours),
OpenStreetMap Overpass, web search, public business **directories**,
and **job postings** (a company hiring HR/admin staff is a hot signal
for HR software). Google Places API stays opt-in with your own key.
Website enrichment reads public homepage/contact/about/team pages for
email (with an MX check), social page links and an owner name,
respecting robots.txt. No login-walled scraping, no evasion tooling.

Every lead gets a transparent **score (0-100) with reasons** and a
hot / warm / cold tier: phone, WhatsApp presence, website, email + MX,
rating, reviews, address, owner found, social page, and signals such
as hiring, multiple branches, a Facebook page with no chat widget.
Leads dedupe across sources by phone, website domain, or name+area.
The Leads page filters by country and tier and sorts hot first;
CSV/Excel/JSON export includes score, tier, reasons, signals, product
type and country.

WhatsApp safety: turn on **"Require my approval before any WhatsApp
message sends"** on the WhatsApp page and queued messages are held
until you approve them (one by one or all held). The daily cap and
send gap still apply after approval.


## Quick start

**Docker (recommended for a server):**

```bash
cp .env.example .env   # set POSTGRES_PASSWORD + WAHA_API_KEY
docker compose up -d --build
# open http://127.0.0.1:8090
```

**Local (your PC):**

```bash
bash run.sh        # venv + deps + Chromium + WAHA + app → http://127.0.0.1:8090
bash stop.sh       # stops the app + WAHA (Postgres is a system service, left running)
```

Or by hand:

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/playwright install chromium
LEADCRM_PORT=8090 .venv/bin/python app.py
```

**First run (3 steps, also shown on the Dashboard until you have leads):**

1. Jobs page → run the **demo** source (fake leads, no Google traffic).
2. WhatsApp page → pick a provider and scan the QR with your phone.
3. Leads page → open a lead and send your first message.

**Database:** SQLite by default (`data/leads.db`, zero config). For
Postgres, either run the terminal wizard — `python setup.py` (creates
or connects a database, creates the app user, writes `config.json`,
copies your SQLite data over) — or set `LEADCRM_DATABASE_URL` (see
`.env.example`). The same code runs on both backends.

## Saved niches

On the Jobs page, set the search form (term, city, area, niche,
product, filters, number type) and hit **"Save niche"**. The preset is
saved by its niche name. Later, one click on **"Search"** next to the
saved niche runs the same search again with the same filters — no
retyping. Delete removes it. Saving the same niche name again replaces
the old preset.

## Export — CSV, Excel, JSON

Every list can leave the app: **Leads** and **Contacts** export the
currently filtered rows as **CSV, Excel (.xlsx) or JSON**; **Inbox**
exports all conversations as CSV; **Analytics** exports the report as
CSV; **Scrape Jobs** exports the job history as CSV. CSV is written
with a UTF-8 BOM so Excel opens Bangla text correctly, and the Excel
file has a bold header row with the top row frozen.

## WhatsApp setup — WAHA (default)

```bash
docker run -d --name waha -p 3000:3000 \
  -e WAHA_API_KEY=leadcrm-local-key \
  -v waha_sessions:/app/.sessions devlikeapro/waha
```

(`run.sh` and `docker compose` do this for you.) Then on the app's
WhatsApp page: provider **waha**, WAHA URL `http://127.0.0.1:3000`,
API key `leadcrm-local-key`, session `default`. The QR shows on the
page — scan it with your phone (Linked devices → Link a device).
After linking, press **"Register webhook in WAHA"** so replies land in
the Inbox. WAHA is unofficial (WhatsApp Web protocol) — use a
**dedicated number, never your main one**, warm it up slowly, and keep
the gap + daily cap on: bulk cold messages can get a number banned,
and no gap setting removes that risk.

**Gap:** on the WhatsApp page pick 30s / 1m / 2m / 3m / 4m / 5m, or
**Random** (a fresh random 30s–5min before every message).

**Templates:** on the WhatsApp page add as many message templates as
you want (`{name}` = business name, `{area}`, `{city}`). Bulk sends
rotate round-robin through the active ones; pause any template to drop
it out of the rotation. Templates can belong to a niche, so pharmacy
leads get pharmacy text and repair-shop leads get repair text. Select
leads on the Leads page and hit **"Send WhatsApp to selected (bulk)"**.

**Number type (Jobs page):** `All numbers` keeps everything,
`Mobile only` keeps only real BD mobiles, `WhatsApp only` checks each
number through WAHA first and skips numbers that aren't on WhatsApp.
If WAHA is down when you scrape with "WhatsApp only", leads are saved
unchecked and the job log says so.

## WhatsApp setup — Baileys (built-in)

Pick provider **baileys** on the WhatsApp page. The app starts its own
gateway (`wa-gateway/`) when it boots — open the page, scan the QR,
and the app sends from your own WhatsApp. No Docker, no second
dashboard. The gateway listens on `127.0.0.1:8091` only, and its
session lives in `wa-gateway/auth/` — never copy or share that folder.
Same unofficial-protocol warning as WAHA above.

## WhatsApp setup — official Cloud API

1. Create an app at developers.facebook.com → add the **WhatsApp** product.
2. Copy the **phone number ID** and a **permanent access token**.
3. On the app's WhatsApp page paste both + the template name.
   The default `hello_world` is Meta's sample template and exists on every
   WhatsApp Business account; for real outreach, create your own template
   (e.g. `lead_intro` with a `{{1}}` business-name parameter) and get it
   approved in the Meta dashboard, then set that name here.
4. Webhook (for replies): the app serves `GET/POST /webhook/whatsapp`.
   Set the callback URL in the Meta app dashboard with the verify token
   from the WhatsApp page. Meta needs a **public https URL** — an SSH
   tunnel is not enough; use a domain or Cloudflare Tunnel pointed at
   the app. Until then, mark replies by hand from the lead detail view.
5. Keep volumes low and human: the daily cap (default 50) and the delay
   between sends are on the WhatsApp page for a reason — bulk cold
   messaging gets numbers banned.

## Configuration

| Setting | Where | Default |
|---|---|---|
| `LEADCRM_HOST` / `LEADCRM_PORT` | env / `.env` | `0.0.0.0` / `8090` |
| `LEADCRM_DATABASE_URL` | env / `config.json` | SQLite `data/leads.db` |
| `LEADCRM_BACKEND` | env | `sqlite` forces SQLite |
| `LEADCRM_LOG_FILE` | env | `./app.log` |
| `WAHA_API_KEY` | env / WhatsApp page | `leadcrm-local-key` |

Health check for monitors and Docker: `GET /health` → `{"status": "ok",
"backend": ..., "leads": ..., "queued": ...}`.

## Tests

```bash
python -m pytest tests/ -q
```

Covers the phone normalizer, the Maps extractor (against a fake Maps
page), sources, the outbox, inbox/webhooks, broadcasts, automations,
the WAHA message-id fix, and booting on an old SQLite file.

## Honest limits

- **Scraping Google Maps is against Google's ToS** (3.2.3(a)). The
  official alternative is the Places API. Only public business listings
  are collected, never personal profiles. Google's page layout changes
  often — if a scrape suddenly saves 0 leads, the selectors in
  `leadcrm/scraper.py` (`SEL`) are the first place to look, and the job
  log will say so.
- **No proxy / fingerprint evasion** is built in, on purpose. If Google
  shows a block page, the job fails with a clear error instead of
  working around it.
- WhatsApp replies need the webhook URL (above). Without it, sending
  still works; replies just don't arrive automatically.
- RAM: ~1.1 GB idle, ~2 GB while a scrape runs (Chromium). A 2 GB VPS
  works but is tight; 4 GB is comfortable. Nothing here needs more.

## Screenshots

Real screens from the live app. Lead names, phone numbers and addresses
are blurred — the data itself is real (116 scraped leads).

![Dashboard](docs/screenshots/dashboard.png)
![Leads](docs/screenshots/leads.png)
![Contacts](docs/screenshots/contacts.png)
![Inbox](docs/screenshots/inbox.png)
![Analytics](docs/screenshots/analytics.png)
![Scrape Jobs](docs/screenshots/jobs.png)

## License

Source-available — see [LICENSE](LICENSE). In short: **you may use it
and self-host it for your own business, free of charge. You may not
change or remove the LeadCRM branding, and you may not resell it or
offer it as a hosted service to others.** Only the copyright holder
(Utility BD) may sell or host it commercially.
