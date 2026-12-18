"""Lead CRM — scrape Google Maps, manage leads, message them on WhatsApp.

Run:  python app.py   (then open http://127.0.0.1:8090)
Pages: / (dashboard), /leads, /jobs, /whatsapp, /logs

How it works: a headless browser opens Google Maps, searches
("pharmacy in Gulshan, Dhaka"), clicks each result, reads the name,
phone, rating and reviews from the detail pane, and saves it as a lead.
The phone number from Maps IS the WhatsApp number — in Bangladesh a
business lists the same mobile for WhatsApp, so no second number is
needed. Messages go out through the outbox (delay + daily cap):
either the official Cloud API (template) or Baileys (your own WhatsApp,
linked by QR — see the WhatsApp page).
"""
import os
import threading

from nicegui import app as fastapi_app, ui

from leadcrm import export as export_svc
from leadcrm import gaps, health as sys_health
from leadcrm import gateway
from leadcrm import jobs as job_runner
from leadcrm import number_types, store, templates, waha, webhook, whatsapp
from leadcrm import product_types
from leadcrm.countries import COUNTRIES, country_options
from leadcrm.phones import normalize_bd_phone

STATUSES = ["new", "contacted", "replied", "qualified", "dead", "opted_out"]
# Backend log shown on the Logs page. Default is the app's own log file
# next to app.py; override with LEADCRM_LOG_FILE (e.g. a pm2 log path).
LOG_FILE = os.environ.get(
    "LEADCRM_LOG_FILE",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.log"))


NAV = [
    ("Dashboard", "/", "dashboard"),
    ("Inbox", "/inbox", "inbox"),
    ("Contacts", "/contacts", "contacts"),
    ("Pipeline", "/pipeline", "view_kanban"),
    ("Leads", "/leads", "people"),
    ("Broadcasts", "/broadcasts", "campaign"),
    ("Automations", "/automations", "smart_toy"),
    ("Analytics", "/analytics", "analytics"),
    ("Scrape Jobs", "/jobs", "travel_explore"),
    ("WhatsApp", "/whatsapp", "chat"),
    ("Logs", "/logs", "article"),
]


def layout(title, subtitle=""):
    """Professional shell: left sidebar + top bar on every page.

    subtitle: one plain sentence saying what this page is for, in
    words a first-time user understands. Every page passes one.
    The top bar also carries a live scrape-job chip: a scrape runs in
    a background worker, so it keeps going when you leave the Jobs
    page — the chip shows it on every page, with a Stop button.
    """
    with ui.left_drawer(value=True).props("show-if-above bordered") as drawer:
        with ui.column().classes("w-full gap-0"):
            ui.label("Lead CRM").classes("text-xl font-bold px-4 pt-4")
            ui.label("Utility BD · lead collection").classes("text-xs text-gray-500 px-4 pb-3")
            ui.separator()
            for label, path, icon in NAV:
                active = label == title
                with ui.link(target=path).classes("no-underline w-full"):
                    with ui.row().classes(
                            "items-center gap-3 px-4 py-2.5 w-full "
                            + ("bg-teal-900 font-bold" if active else "hover:bg-gray-800")):
                        ui.icon(icon).classes(
                            "text-xl " + ("text-teal-400" if active else "text-gray-500"))
                        ui.label(label).classes("text-gray-200")
            ui.separator()
            ui.label("Scrape → WhatsApp → close").classes("text-xs text-gray-400 px-4 py-3")
    with ui.header().classes("items-center justify-between"):
        with ui.row().classes("items-center gap-2"):
            ui.button(icon="menu", on_click=drawer.toggle).props("flat round dense color=white")
            ui.label(title).classes("text-lg font-bold text-white")
        with ui.row().classes("items-center gap-3"):
            job_chip = ui.label("").classes("text-sm text-teal-300")
            job_stop = ui.button(icon="stop", on_click=lambda: (
                job_runner.stop_job(),
                ui.notify("Stopping the scrape…", type="info"))
            ).props("flat round dense color=white").classes("hidden")
            cfg = store.get_all_settings()
            ui.label(f"WhatsApp: {cfg.get('wa_provider') or 'baileys'}").classes("text-sm text-white")
            ram_chip = ui.label("RAM …").classes("text-sm text-white")

    def _ram():
        try:
            h = sys_health.get_health()
            if h["ram"]:
                ram_chip.text = (f"RAM {h['ram']['used_mb']:,} / "
                                 f"{h['ram']['total_mb']:,} MB ({h['ram']['percent']}%)")
                ram_chip.update()
        except Exception:
            pass
        try:
            running = store.get_running_job()
            if running:
                job_chip.text = (f"● Scraping: {running['query']} — "
                                 f"{running['saved']} saved")
                job_chip.classes(remove="hidden")
                job_stop.classes(remove="hidden")
            else:
                job_chip.text = ""
                job_chip.classes(add="hidden")
                job_stop.classes(add="hidden")
            job_chip.update()
            job_stop.update()
        except Exception:
            pass

    ui.timer(3.0, _ram)
    _ram()
    if subtitle:
        ui.label(subtitle).classes("text-sm text-gray-500 mt-1")


def stat_card(label, value):
    with ui.card().classes("w-40"):
        v = ui.label(str(value)).classes("text-3xl font-bold")
        ui.label(label).classes("text-sm text-gray-500")
        return v


# ---------- Health + API proxies for the Baileys gateway ----------

@fastapi_app.get("/health")
def api_health():
    """Plain health check for Docker / uptime monitors. No auth: it
    reveals only counts, never data."""
    from leadcrm import db
    stats = store.get_stats()
    return {"status": "ok", "backend": db.backend(),
            "leads": stats["total"], "queued": stats["queued"]}


@fastapi_app.get("/api/wa-status")
def api_wa_status():
    gw = store.get_setting("wa_gateway_url") or "http://127.0.0.1:8091"
    return whatsapp.gateway_status(gw) or {"connected": False, "user": None,
                                           "hasQr": False, "error": "unreachable"}


@fastapi_app.get("/api/wa-qr")
def api_wa_qr():
    gw = store.get_setting("wa_gateway_url") or "http://127.0.0.1:8091"
    qr = whatsapp.gateway_qr(gw)
    return {"qr": qr} if qr else {"qr": None}


@fastapi_app.post("/api/wa-logout")
def api_wa_logout():
    gw = store.get_setting("wa_gateway_url") or "http://127.0.0.1:8091"
    return {"ok": whatsapp.gateway_logout(gw)}


# ---------- Dashboard ----------

@ui.page("/")
def dashboard():
    layout("Dashboard", "Your leads, messages and system at a glance.")

    stats = store.get_stats()
    # First run: no leads yet — show the three steps instead of empty
    # charts, so a new user never wonders what to do first.
    if stats["total"] == 0:
        with ui.card().classes("w-full mt-2"):
            ui.label("Get started — three steps").classes("text-lg font-bold")
            ui.label("No leads yet. This is the whole loop:").classes("text-sm text-gray-500")
            with ui.row().classes("gap-4 mt-2"):
                with ui.card().classes("flex-1"):
                    ui.label("1. Find leads").classes("font-bold")
                    ui.label("Run a demo scrape first — fake leads, no"
                             " Google traffic. Then try a real search.").classes("text-sm text-gray-500")
                    ui.button("Open Scrape Jobs",
                              on_click=lambda: ui.navigate.to("/jobs")
                              ).props("color=primary")
                with ui.card().classes("flex-1"):
                    ui.label("2. Connect WhatsApp").classes("font-bold")
                    ui.label("Pick WAHA or Baileys, scan the QR with your"
                             " phone, and the app can send for you.").classes("text-sm text-gray-500")
                    ui.button("Open WhatsApp",
                              on_click=lambda: ui.navigate.to("/whatsapp")
                              ).props("color=primary")
                with ui.card().classes("flex-1"):
                    ui.label("3. Send a message").classes("font-bold")
                    ui.label("Open a lead, pick a template and send — or"
                             " send to many at once from Broadcasts.").classes("text-sm text-gray-500")
                    ui.button("Open Leads",
                              on_click=lambda: ui.navigate.to("/leads")
                              ).props("color=primary")
    stat_labels = {}
    with ui.row().classes("mt-2"):
        stat_labels["total"] = stat_card("Total leads", stats["total"])
        for s in ["new", "contacted", "replied", "qualified"]:
            stat_labels[s] = stat_card(s.capitalize(), stats["by_status"].get(s, 0))
        stat_labels["queued"] = stat_card("WhatsApp queued", stats["queued"])
        stat_labels["sent_today"] = stat_card("Sent today", stats["sent_today"])

    with ui.row().classes("w-full mt-4 gap-4"):
        with ui.card().classes("flex-1"):
            ui.label("Leads by status").classes("font-bold")
            status_chart = ui.echart({
                "tooltip": {},
                "xAxis": {"type": "category", "data": STATUSES},
                "yAxis": {"type": "value"},
                "series": [{"type": "bar",
                            "data": [stats["by_status"].get(s, 0) for s in STATUSES]}],
            }).classes("w-full h-56")
        with ui.card().classes("flex-1"):
            ui.label("New leads — last 14 days").classes("font-bold")
            days = store.get_leads_by_day(14)
            day_chart = ui.echart({
                "tooltip": {},
                "xAxis": {"type": "category", "data": [d for d, _ in days]},
                "yAxis": {"type": "value"},
                "series": [{"type": "line", "data": [n for _, n in days]}],
            }).classes("w-full h-56")

    with ui.card().classes("w-full mt-4"):
        ui.label("System — live").classes("font-bold")
        health_lbl = ui.label("Reading…").classes("text-sm")
        ram_bar = ui.linear_progress(value=0).classes("w-full")
        ram_lbl = ui.label("").classes("text-sm text-gray-500")
        cpu_lbl = ui.label("").classes("text-sm text-gray-500")
        disk_lbl = ui.label("").classes("text-sm text-gray-500")

    ui.label("Recent activity").classes("text-xl font-bold mt-6")
    activity = ui.column().classes("w-full")

    ui.label("Recent scrape jobs").classes("text-xl font-bold mt-6")
    jobs_table = ui.table(
        columns=[
            {"name": "id", "label": "ID", "field": "id"},
            {"name": "query", "label": "Search", "field": "query"},
            {"name": "city", "label": "City", "field": "city"},
            {"name": "status", "label": "Status", "field": "status"},
            {"name": "found", "label": "Found", "field": "found"},
            {"name": "saved", "label": "New saved", "field": "saved"},
            {"name": "started_at", "label": "Started", "field": "started_at"},
        ],
        rows=store.list_jobs(limit=8), row_key="id", pagination=8,
    ).classes("w-full")

    def refresh():
        try:
            st = store.get_stats()
            for k, lbl in stat_labels.items():
                lbl.text = str(st["by_status"].get(k, st.get(k, 0))
                               if k in STATUSES else st.get(k, 0))
                lbl.update()
            h = sys_health.get_health()
            if h["ram"]:
                ram_bar.value = h["ram"]["percent"] / 100
                ram_lbl.text = (f"RAM {h['ram']['used_mb']:,} / "
                                f"{h['ram']['total_mb']:,} MB "
                                f"({h['ram']['percent']}%) — app uses "
                                f"{h['app_rss_mb']} MB")
                cpu_lbl.text = f"CPU {h['cpu_percent']}%"
                disk_lbl.text = (f"Disk {h['disk']['used_mb']:,} / "
                                 f"{h['disk']['total_mb']:,} MB "
                                 f"({h['disk']['percent']}%)")
                health_lbl.text = "Live — updates every 3s"
            else:
                health_lbl.text = "System stats unavailable (psutil missing)"
            ram_bar.update()
            ram_lbl.update()
            cpu_lbl.update()
            disk_lbl.update()
            health_lbl.update()
            activity.clear()
            with activity:
                for ev in store.get_recent_events(limit=10):
                    ui.label(f"{ev['created_at']} — {ev['business_name']}: "
                             f"{ev['event_type']} ({ev['channel']})"
                             f"{' — ' + ev['body'] if ev['body'] else ''}"
                             ).classes("text-sm")
            jobs_table.rows = store.list_jobs(limit=8)
            jobs_table.update()
        except Exception:
            pass

    ui.timer(3.0, refresh)
    refresh()


LEAD_COLUMNS = [
    {"name": "id", "label": "ID", "field": "id"},
    {"name": "business_name", "label": "Business", "field": "business_name"},
    {"name": "phone_raw", "label": "Phone", "field": "phone_raw"},
    {"name": "has_whatsapp", "label": "WhatsApp?", "field": "has_whatsapp"},
    {"name": "category", "label": "Category", "field": "category"},
    {"name": "city", "label": "City", "field": "city"},
    {"name": "niche", "label": "Niche", "field": "niche"},
    {"name": "rating", "label": "★", "field": "rating"},
    {"name": "status", "label": "Status", "field": "status"},
    {"name": "score", "label": "Score", "field": "score"},
    {"name": "score_tier", "label": "Tier", "field": "score_tier"},
    {"name": "country", "label": "Country", "field": "country"},
    {"name": "product_type", "label": "Product type",
     "field": "product_type"},
]


@ui.page("/leads")
def leads_page():
    layout("Leads", "Every business you scraped. Click one to see its history, or send it a WhatsApp message.")

    def refresh():
        try:
            table.rows = store.get_leads(
                search=search.value, status=status_sel.value or "",
                niche=niche_in.value or "",
                country=country_sel.value or "",
                tier=tier_sel.value or "")
            table.update()
        except Exception as e:  # noqa: BLE001 — refresh must not kill the page
            ui.notify(f"refresh failed: {e}", type="negative")

    with ui.row().classes("items-end gap-2 mt-2"):
        search = ui.input("Search name / phone / address").classes("w-64")
        status_sel = ui.select([""] + STATUSES, value="", label="Status").classes("w-40")
        niche_in = ui.input("Niche").classes("w-40")
        country_sel = ui.select({"": "All countries",
                                 **country_options()},
                                value="", label="Country").classes("w-48")
        tier_sel = ui.select({"": "All tiers", "hot": "Hot",
                              "warm": "Warm", "cold": "Cold"},
                             value="", label="Lead tier").classes("w-36")
        ui.button("Search", on_click=refresh)
    with ui.row().classes("items-center gap-2 mt-2"):
        ui.label("Export the filtered leads:").classes("text-sm text-gray-500")
        ui.button("CSV", on_click=lambda: export_leads("csv")).props("flat dense")
        ui.button("Excel", on_click=lambda: export_leads("xlsx")).props("flat dense")
        ui.button("JSON", on_click=lambda: export_leads("json")).props("flat dense")

    def export_leads(kind):
        rows = store.get_leads(
            search=search.value, status=status_sel.value or "",
            niche=niche_in.value or "", country=country_sel.value or "",
            tier=tier_sel.value or "", limit=5000)
        if not rows:
            ui.notify("Nothing to export — no leads match these filters",
                      type="warning")
            return
        stamp = export_svc.today_stamp()
        if kind == "csv":
            ui.download(export_svc.leads_to_csv(rows).encode("utf-8"),
                        f"leads-{stamp}.csv")
        elif kind == "xlsx":
            ui.download(export_svc.leads_to_xlsx(rows),
                        f"leads-{stamp}.xlsx")
        else:
            ui.download(export_svc.leads_to_json(rows).encode("utf-8"),
                        f"leads-{stamp}.json")
        ui.notify(f"Exported {len(rows)} lead(s) as {kind.upper()}",
                  type="positive")

    table = ui.table(columns=LEAD_COLUMNS, rows=[], row_key="id",
                     pagination=15, selection="multiple").classes("w-full mt-2")

    def send_bulk():
        if not table.selected:
            ui.notify("Select one or more leads first", type="warning")
            return
        cfg = store.get_all_settings()
        ready, reason = whatsapp.is_ready(cfg)
        if not ready:
            ui.notify(reason, type="warning")
            return
        queued, skipped = 0, 0
        for row in table.selected:
            qid = whatsapp.enqueue_with_rotation(row["id"])
            if qid:
                queued += 1
            else:
                skipped += 1
        ui.notify(f"Queued {queued} WhatsApp message(s)"
                  + (f" — {skipped} skipped (opted out / no phone)" if skipped else "")
                  + f" — gap: {gaps.gap_label(cfg.get('wa_gap') or gaps.DEFAULT_GAP)},"
                  f" templates rotate", type="positive")
        refresh()

    def on_row_click(e):
        """Click a row -> the same contact dialog as 'Open selected'."""
        row = None
        for a in (e.args or []):
            if isinstance(a, dict) and "id" in a:
                row = a
                break
        if row:
            open_lead([row])

    table.on("row-click", on_row_click)

    def open_lead(rows=None):
        """Contact dialog — one section per lead, each with its own edit /
        send / status / delete. A row click passes [that row]; 'Open
        selected' passes every selected row."""
        rows = rows if rows is not None else table.selected
        if not rows:
            ui.notify("Select a lead first", type="warning")
            return
        leads = []
        for r in rows:
            lead, events = store.get_lead(r["id"])
            if lead:
                leads.append((lead, events))
        if not leads:
            return

        def lead_section(lead, events):
            def save_changes():
                ok, err = store.edit_lead(
                    lead["id"],
                    business_name=(name_in.value or "").strip() or lead["business_name"],
                    phone_raw=(phone_in.value or "").strip(),
                    city=(city_in.value or "").strip(),
                    niche=(niche_in.value or "").strip(),
                    email=(email_in.value or "").strip(),
                    website=(web_in.value or "").strip())
                if not ok:
                    ui.notify(err or "Could not save", type="warning")
                    return
                store.update_lead(lead["id"], status=status_in.value)
                ui.notify("Saved", type="positive")
                refresh()

            def save_notes():
                store.update_lead(lead["id"], notes=notes_in.value)
                ui.notify("Notes saved", type="positive")

            def send_wa():
                cfg = store.get_all_settings()
                ready, reason = whatsapp.is_ready(cfg)
                if not ready:
                    ui.notify(reason, type="warning")
                    return
                qid = whatsapp.enqueue_with_rotation(lead["id"])
                if qid:
                    ui.notify(f"Queued WhatsApp message (#{qid}) — via "
                              f"{cfg.get('wa_provider') or 'baileys'}", type="positive")
                else:
                    ui.notify("Cannot message this lead (opted out or no phone)",
                              type="negative")

            def mark_replied():
                store.update_lead(lead["id"], status="replied")
                ui.notify("Marked as replied", type="positive")
                refresh()

            def opt_out():
                store.opt_out_lead(lead["id"], "opted out from CRM")
                ui.notify("Opted out — queued messages cancelled", type="positive")
                dlg.close()
                refresh()

            def do_delete():
                if not delete_state["armed"]:
                    delete_state["armed"] = True
                    ui.notify("Click Delete again to confirm — this removes the"
                              " contact, its history and its queued messages.",
                              type="warning")
                    return
                if store.delete_lead(lead["id"]):
                    ui.notify("Contact deleted", type="positive")
                dlg.close()
                refresh()

            ui.label(lead["business_name"]).classes("text-lg font-bold")
            ui.label(f"{lead['category'] or '—'} · {lead['address'] or '—'}"
                     f" · {lead['city'] or '—'} · Source: {lead['source']}"
                     f" · Rating {lead['rating']} ({lead['review_count']} reviews)"
                     f" · Attempts: {lead['contact_attempts']}").classes("text-sm text-gray-500")
            with ui.grid(columns=2).classes("gap-2 w-full mt-2"):
                name_in = ui.input("Business name", value=lead["business_name"])
                phone_in = ui.input("Phone", value=lead["phone_raw"] or "")
                city_in = ui.input("City", value=lead["city"] or "")
                niche_in = ui.input("Niche", value=lead["niche"] or "")
                email_in = ui.input("Email", value=lead["email"] or "")
                web_in = ui.input("Website", value=lead["website"] or "")
            with ui.row().classes("items-end gap-2 mt-2"):
                status_in = ui.select(STATUSES, value=lead["status"]).classes("w-40")
                ui.button("Save changes", on_click=save_changes)
            notes_in = ui.textarea("Notes", value=lead.get("notes") or "").classes("w-full")
            ui.button("Save notes", on_click=save_notes)
            with ui.row().classes("gap-2 mt-2"):
                ui.button("Send WhatsApp", on_click=send_wa)
                ui.button("Mark replied", on_click=mark_replied)
                ui.button("Opt out", on_click=opt_out).props("color=negative")
            delete_state = {"armed": False}
            ui.button("Delete contact", on_click=do_delete).props("color=negative flat")
            ui.label("History").classes("font-bold mt-3")
            for ev in events[:15]:
                ui.label(f"{ev['created_at']} — {ev['event_type']}"
                         f" ({ev['channel']}) {ev['body'] or ''}").classes("text-sm")

        with ui.dialog() as dlg:
            with ui.card().classes("w-[560px]"):
                if len(leads) > 1:
                    ui.label(f"{len(leads)} contacts selected").classes("text-xl font-bold")
                for i, (lead, events) in enumerate(leads):
                    if i:
                        ui.separator().classes("my-4")
                    lead_section(lead, events)
                ui.button("Close", on_click=dlg.close).classes("mt-3")
        dlg.open()

    with ui.row().classes("gap-2 mt-2"):
        ui.button("Open selected", on_click=open_lead)
        ui.button("Send WhatsApp to selected (bulk)", on_click=send_bulk).props("color=primary")
        ui.button("Refresh", on_click=refresh)

    def add_contact():
        name = (add_name.value or "").strip()
        raw = (add_phone.value or "").strip()
        phone = normalize_bd_phone(raw)
        if not name:
            ui.notify("Give the contact a name", type="warning")
            return
        if not phone:
            ui.notify("That phone number looks invalid — use 01XXXXXXXXX",
                      type="warning")
            return
        _lid, is_new = store.upsert_lead({
            "business_name": name, "phone_raw": raw,
            "city": (add_city.value or "").strip(),
            "niche": (add_niche.value or "").strip(),
            "email": (add_email.value or "").strip(),
            "website": (add_web.value or "").strip(),
            "source": "manual"})
        if is_new:
            try:
                from leadcrm import inbox as _inbox
                _inbox.on_new_lead(_lid)
            except Exception:
                pass
        if is_new:
            ui.notify(f"Added {name} — click its row to message them", type="positive")
        else:
            ui.notify("That phone is already in your leads", type="warning")
        for w in (add_name, add_phone, add_city, add_niche, add_email, add_web):
            w.value = ""
        refresh()

    with ui.card().classes("w-full mt-4"):
        ui.label("Add a new contact").classes("font-bold")
        ui.label("Someone you already know — not scraped. They join the list"
                 " and you can message them right away.").classes("text-sm text-gray-500")
        with ui.row().classes("gap-2 mt-2"):
            add_name = ui.input("Business / person name *").classes("w-64")
            add_phone = ui.input("Phone (01XXXXXXXXX) *").classes("w-48")
            add_city = ui.input("City").classes("w-40")
            add_niche = ui.input("Niche (e.g. pharmacy)").classes("w-48")
        with ui.row().classes("gap-2 mt-2"):
            add_email = ui.input("Email").classes("w-64")
            add_web = ui.input("Website").classes("w-64")
            ui.button("Add contact", on_click=add_contact).props("color=primary")
    refresh()


@ui.page("/jobs")
def jobs_page():
    layout("Scrape Jobs", "Find new businesses and save them as leads. A scrape keeps running in the background even if you leave this page.")
    ui.label("A headless browser opens Google Maps, searches, clicks each"
             " result and reads name / phone / rating from the detail pane."
             " Runs until you press Stop, max results is hit, or the list"
             " runs out. Demo source uses fake leads — no Google traffic."
             ).classes("text-sm text-gray-500")
    ui.label("Runs in the background: you can leave this page — or close"
             " the tab — and the scrape keeps going. The top bar shows it"
             " on every page, with a Stop button. If the app itself"
             " restarts, the job stops and the Jobs list says so."
             ).classes("text-sm text-teal-400")

    def start():
        if job_runner.active_job_id() is not None:
            ui.notify("A scrape is already running", type="warning")
            return
        try:
            max_results = int(max_in.value or 100)
            min_rating = float(min_rating_in.value) if min_rating_in.value.strip() else None
            min_reviews = int(min_reviews_in.value or 0)
        except ValueError:
            ui.notify("Max results / rating / reviews must be numbers", type="negative")
            return
        job_id = store.create_job(
            query_in.value.strip(), city_in.value.strip(),
            niche_in.value.strip(), product_in.value.strip(),
            source_sel.value, max_results,
            area=area_in.value.strip(), min_rating=min_rating,
            min_reviews=min_reviews, has_phone_only=phone_only.value,
            number_type=(number_type_sel.value or "all"),
            country=country_sel.value or "BD",
            product_type=product_type_in.value.strip(),
            areas=areas_in.value.strip())
        ok, msg = job_runner.start_job(job_id)
        ui.notify(msg, type="positive" if ok else "negative")
        refresh()

    def stop():
        ok, msg = job_runner.stop_job()
        ui.notify(msg, type="positive" if ok else "warning")

    with ui.card().classes("w-full mt-2"):
        ui.label("Find leads by product type").classes("font-bold")
        ui.label("Describe the type of SaaS product, pick a country and"
                 " city, then build the search. The target businesses"
                 " and keywords are filled in for you and stay editable"
                 " before you scrape.").classes("text-sm text-gray-500")
        with ui.row().classes("items-end gap-2 mt-2"):
            product_type_in = ui.input(
                "Product type",
                placeholder="e.g. HRIS / HR software, pharmacy software,"
                            " repair shop software, chat commerce,"
                            " or describe any SaaS").classes("w-96")
            country_sel = ui.select(country_options(), value="BD",
                                    label="Country").classes("w-52")
            city_in = ui.input("City", value="Dhaka").classes("w-40")
            ui.button("Build search", on_click=lambda: build_search())
        derived_lbl = ui.label("").classes("text-sm text-teal-400")
        with ui.row().classes("items-end gap-2 mt-2"):
            query_in = ui.textarea(
                "Search keywords (one per line, editable)",
                value="pharmacy").classes("w-72")
            area_in = ui.input("Area (optional)", value="").classes("w-40")
            areas_in = ui.textarea(
                "More areas (one per line, optional)").classes("w-56")
            niche_in = ui.input("Niche", value="").classes("w-36")
            product_in = ui.input("Product", value="").classes("w-36")
            source_sel = ui.select(
                {"all": "All sources",
                 "maps": "Google Maps", "osm": "OpenStreetMap",
                 "web": "Web search", "directory": "Directories",
                 "jobs": "Job postings (hiring signal)",
                 "places": "Google Places API", "demo": "Demo"},
                value="all", label="Source").classes("w-60")
            max_in = ui.input("Max results", value="100").classes("w-28")

        def build_search():
            plan = product_types.derive(product_type_in.value,
                                        country_sel.value or "BD",
                                        city_in.value.strip())
            query_in.value = chr(10).join(plan["keywords"])
            niche_in.value = plan["family"]
            product_in.value = product_type_in.value.strip()
            if not city_in.value.strip():
                city_in.value = plan["city"]
            derived_lbl.text = (
                f"{plan['label']} in {plan['country_name']}: targets "
                + ", ".join(plan["targets"][:6])
                + " | hot signals: " + ", ".join(plan["signals"])
                + " | cities: " + ", ".join(plan["cities"][:6]))
            ui.notify("Search built - edit keywords if needed, "
                      "then Start scrape", type="positive")
        ui.label("All = Maps + OpenStreetMap + web + directories +"
                 " job postings — free, no"
                 " key. Google Places API is the official Google source and"
                 " needs a key below.").classes("text-xs text-gray-500")
        with ui.row().classes("items-end gap-2 mt-2"):
            min_rating_in = ui.input("Min rating (optional)").classes("w-40")
            min_reviews_in = ui.input("Min reviews (optional)").classes("w-40")
            phone_only = ui.checkbox("Only leads with a phone number", value=True)
            number_type_sel = ui.select(
                {v: label for v, label in number_types.NUMBER_TYPES},
                value="all", label="Number type").classes("w-64")
        with ui.row().classes("gap-2 mt-2"):
            ui.button("Start scrape", on_click=start).props("color=primary")
            ui.button("Stop", on_click=stop).props("color=negative")

    with ui.card().classes("w-full mt-2"):
        ui.label("Google Places API key (optional)").classes("font-medium")
        ui.label("Official Google source. Get a key at Google Cloud Console"
                 " → Places API (new). Without a key the 'Google Places API'"
                 " source is skipped.").classes("text-xs text-gray-500")
        places_key_in = ui.input(
            "Places API key",
            value=(store.get_all_settings().get("google_places_api_key")
                   or ""),
            password=True).classes("w-full")

        def save_places_key():
            store.set_setting("google_places_api_key",
                              places_key_in.value.strip())
            ui.notify("Places API key saved", type="positive")

        ui.button("Save Places key", on_click=save_places_key)

    def save_niche():
        try:
            max_results = int(max_in.value or 100)
            min_rating = float(min_rating_in.value) if min_rating_in.value.strip() else None
            min_reviews = int(min_reviews_in.value or 0)
        except ValueError:
            ui.notify("Max results / rating / reviews must be numbers", type="negative")
            return
        nid = store.save_niche({
            "name": niche_in.value.strip() or query_in.value.strip(),
            "query": query_in.value.strip(), "city": city_in.value.strip(),
            "area": area_in.value.strip(), "niche": niche_in.value.strip(),
            "product": product_in.value.strip(), "source": source_sel.value,
            "max_results": max_results, "min_rating": min_rating,
            "min_reviews": min_reviews, "has_phone_only": phone_only.value,
            "number_type": number_type_sel.value or "all"})
        if nid:
            ui.notify(f"Niche saved — click it any time to search it again",
                      type="positive")
            refresh_niches()
        else:
            ui.notify("Fill in a search term first", type="warning")

    def search_niche(n):
        # Load the saved preset into the form and start the scrape.
        query_in.value = n["query"]
        city_in.value = n["city"] or ""
        area_in.value = n["area"] or ""
        niche_in.value = n["niche"] or ""
        product_in.value = n["product"] or ""
        source_sel.value = n["source"] or "maps"
        max_in.value = str(n["max_results"] or 100)
        min_rating_in.value = "" if n["min_rating"] is None else str(n["min_rating"])
        min_reviews_in.value = str(n["min_reviews"] or 0)
        phone_only.value = bool(n["has_phone_only"])
        number_type_sel.value = n["number_type"] or "all"
        start()

    niches_list = ui.column().classes("w-full mt-2")

    def refresh_niches():
        niches_list.clear()
        with niches_list:
            rows = store.list_niches()
            if not rows:
                ui.label("No saved niches yet — set the form above and"
                         " hit “Save niche”.").classes("text-sm text-gray-500")
            for n in rows:
                with ui.card().classes("w-full"):
                    with ui.row().classes("items-center justify-between w-full"):
                        ui.label(f"{n['name']} — {n['query']} in "
                                 f"{n['area'] + ', ' if n['area'] else ''}"
                                 f"{n['city']} ({n['source']},"
                                 f" {n['number_type']})").classes("font-bold")
                        with ui.row().classes("gap-2"):
                            ui.button("Search", on_click=lambda n=n: search_niche(n)
                                      ).props("color=primary dense")
                            ui.button("Delete", on_click=lambda n=n: (
                                store.delete_niche(n["id"]),
                                refresh_niches())).props("flat dense color=negative")

    with ui.card().classes("w-full mt-2"):
        ui.label("Saved niches").classes("font-bold")
        ui.label("Save the search above as a niche — later, one click on"
                 " “Search” runs the same search again, same filters and"
                 " all.").classes("text-sm text-gray-500")
        with ui.row().classes("gap-2 mt-2"):
            ui.button("Save niche", on_click=save_niche)
        refresh_niches()

    status_lbl = ui.label("No scrape running").classes("font-bold mt-4")
    progress = ui.linear_progress(value=0).classes("w-full")
    progress_lbl = ui.label("").classes("text-sm text-gray-500")
    log_area = ui.textarea("Job log — live").props("readonly autogrow").classes("w-full")
    history = ui.table(
        columns=[
            {"name": "id", "label": "ID", "field": "id"},
            {"name": "query", "label": "Search", "field": "query"},
            {"name": "city", "label": "City", "field": "city"},
            {"name": "source", "label": "Source", "field": "source"},
            {"name": "status", "label": "Status", "field": "status"},
            {"name": "found", "label": "Found", "field": "found"},
            {"name": "saved", "label": "New saved", "field": "saved"},
            {"name": "error", "label": "Error", "field": "error"},
        ],
        rows=[], row_key="id", pagination=10).classes("w-full mt-2")

    def export_jobs():
        rows = store.list_jobs(limit=500)
        if not rows:
            ui.notify("No jobs to export yet", type="warning")
            return
        ui.download(export_svc.jobs_to_csv(rows).encode("utf-8"),
                    f"jobs-{export_svc.today_stamp()}.csv")
        ui.notify(f"Exported {len(rows)} job(s)", type="positive")

    ui.button("Export job history (CSV)", on_click=export_jobs).props("flat")

    def refresh():
        try:
            running = store.get_running_job()
            job = running or (store.list_jobs(limit=1)[0] if store.list_jobs(limit=1) else None)
            if job:
                max_r = job["max_results"] or 1
                progress.value = min(1.0, (job["saved"] or 0) / max_r)
                progress_lbl.text = (f"{job['saved']} / {job['max_results']} saved"
                                     f" · {job['found']} found"
                                     f" · {job.get('skipped') or 0} skipped by filters")
                progress.update()
                progress_lbl.update()
                if running:
                    status_lbl.text = (f"Running #{running['id']}: {running['query']} in "
                                       f"{running.get('area') or ''} {running['city']} — "
                                       f"found {running['found']}, saved {running['saved']}")
                else:
                    status_lbl.text = (f"Last job #{job['id']}: {job['status']} — "
                                       f"found {job['found']}, saved {job['saved']}"
                                       + (f" — {job['error']}" if job.get("error") else ""))
                status_lbl.update()
                log_area.value = job.get("log") or ""
            else:
                status_lbl.text = "No scrape running"
                status_lbl.update()
            log_area.update()
            history.rows = store.list_jobs(limit=10)
            history.update()
        except Exception:
            pass

    ui.timer(1.5, refresh)
    refresh()


@ui.page("/whatsapp")
def whatsapp_page():
    layout("WhatsApp", "Connect your WhatsApp and choose how messages go out.")
    cfg = store.get_all_settings()
    provider = cfg.get("wa_provider") or "baileys"

    def save_provider():
        store.set_setting("wa_provider", provider_sel.value)
        ui.notify(f"Provider set to {provider_sel.value} — "
                  "new messages use it from now on", type="positive")

    def save_gap():
        store.set_setting("wa_gap", gap_sel.value)
        try:
            cap = int(cap_in.value.strip() or 50)
        except ValueError:
            ui.notify("Daily cap must be a number", type="negative")
            return
        store.set_setting("wa_daily_cap", str(cap))
        ui.notify(f"Gap between sends: {gaps.gap_label(gap_sel.value)}"
                  f" · max {cap} messages a day", type="positive")

    with ui.row().classes("items-end gap-2 mt-2"):
        provider_sel = ui.select(["baileys", "waha", "cloud"], value=provider,
                                 label="Send messages via").classes("w-64")
        ui.button("Save provider", on_click=save_provider)
    ui.label("Baileys = the built-in WhatsApp in this app (QR login below,"
             " nothing else to run). WAHA = the same idea through Docker."
             " Cloud = Meta's official API — needs a Meta app, no QR. Pick"
             " one; the QR and the settings below follow your pick."
             ).classes("text-sm text-gray-500")

    ui.label("Sending limits — these apply to every provider.").classes("font-bold mt-4")
    ui.label("Gap between bulk sends. Random means a fresh random gap of"
             " 30s–5min before every message. There is no published 'safe'"
             " number — the gap only lowers the ban risk. The daily cap is"
             " a hard stop: once it is hit, nothing more goes out today."
             ).classes("text-sm text-gray-500")
    with ui.row().classes("items-end gap-2 mt-2"):
        gap_sel = ui.select(
            {v: label for v, label, _s in gaps.GAP_OPTIONS},
            value=cfg.get("wa_gap") or gaps.DEFAULT_GAP,
            label="Gap between sends").classes("w-64")
        cap_in = ui.input("Max messages per day",
                          value=cfg.get("wa_daily_cap") or "50").classes("w-48")
        ui.button("Save limits", on_click=save_gap)
    with ui.row().classes("items-center gap-2 mt-2"):
        approval_chk = ui.checkbox(
            "Require my approval before any WhatsApp message sends",
            value=cfg.get("wa_require_approval") == "1")
        ui.button("Save approval setting", on_click=lambda: (
            store.set_setting("wa_require_approval",
                              "1" if approval_chk.value else "0"),
            ui.notify("Approval setting saved", type="positive")))

    # --- Connect WhatsApp — QR login, right here in this dashboard ---
    ui.label("Connect WhatsApp — scan the QR to log in").classes("text-xl font-bold mt-6")
    ui.label("Your own WhatsApp number logs in here, in this dashboard — "
             "no second service to open. Linked devices → Link a device, "
             "then scan.").classes("text-sm text-gray-500")
    qr_area = ui.column().classes("w-full mt-2")
    qr_timer = {"timer": None}

    def waha_conn():
        return (cfg.get("wa_waha_url") or waha.DEFAULT_URL,
                cfg.get("wa_waha_api_key") or "",
                cfg.get("wa_waha_session") or waha.DEFAULT_SESSION)

    def do_create_start():
        url, key, session = waha_conn()
        ok, err = waha.create_session(url, key, session)
        if ok:
            ok, err = waha.start_session(url, key, session)
        ui.notify("Session started — the QR will appear below" if ok
                  else f"Could not start session: {err}",
                  type="positive" if ok else "negative")
        if qr_timer["timer"] is not None:
            qr_timer["timer"].active = True
        refresh_qr()

    def do_start():
        url, key, session = waha_conn()
        ok, err = waha.start_session(url, key, session)
        ui.notify("Session started — the QR will appear below" if ok
                  else f"Could not start session: {err}",
                  type="positive" if ok else "negative")
        if qr_timer["timer"] is not None:
            qr_timer["timer"].active = True
        refresh_qr()

    def do_logout():
        url, key, session = waha_conn()
        ok, err = waha.logout_session(url, key, session)
        ui.notify("Logged out — scan the QR to log in again" if ok
                  else f"Could not log out: {err}",
                  type="positive" if ok else "negative")
        if qr_timer["timer"] is not None:
            qr_timer["timer"].active = True
        refresh_qr()

    def do_gateway_logout():
        gw = store.get_setting("wa_gateway_url") or "http://127.0.0.1:8091"
        ok = whatsapp.gateway_logout(gw)
        ui.notify("WhatsApp unlinked — a fresh QR will appear" if ok
                  else "Could not reach the gateway",
                  type="positive" if ok else "negative")
        if qr_timer["timer"] is not None:
            qr_timer["timer"].active = True
        refresh_qr()

    def refresh_qr_baileys():
        gw = store.get_setting("wa_gateway_url") or "http://127.0.0.1:8091"
        if not gateway.is_installed():
            ui.label("Built-in WhatsApp is not installed yet.").classes("text-sm")
            ui.label("Run: cd wa-gateway && npm install — or restart the app"
                     " with run.sh, which installs it.").classes("text-xs text-gray-500")
            return
        if not gateway.ensure_gateway(gw):
            ui.label("Could not start the built-in gateway.").classes("text-sm")
            ui.label("Check wa-gateway/gateway.log for the reason.").classes("text-xs text-gray-500")
            ui.button("Try again", on_click=refresh_qr)
            return
        st = whatsapp.gateway_status(gw)
        if st and st.get("connected"):
            if qr_timer["timer"] is not None:
                qr_timer["timer"].active = False
            ui.label(f"Connected ✓ — {st.get('user') or 'linked number'}"
                     " is sending.").classes("text-sm")
            ui.button("Log out (disconnect this number)",
                      on_click=do_gateway_logout).props("flat color=negative")
        elif st and st.get("hasQr"):
            ui.label("Scan with WhatsApp on your phone"
                     " (Linked devices → Link a device).").classes("text-sm")
            qr = whatsapp.gateway_qr(gw)
            if qr:
                ui.image(qr).classes("w-64 h-64")
            else:
                ui.label("QR is being generated — press Refresh in a few seconds.").classes("text-sm")
            ui.button("Refresh QR", on_click=refresh_qr)
        else:
            ui.label("Gateway is starting — a QR will appear shortly…").classes("text-sm")
            ui.button("Refresh", on_click=refresh_qr)

    def refresh_qr_waha():
        url, key, session = waha_conn()
        state, err = waha.session_status(url, key, session)
        if state == "WORKING":
            if qr_timer["timer"] is not None:
                qr_timer["timer"].active = False
            ui.label(f"Connected ✓ — session '{session}' is logged in.").classes("text-sm")
            ui.button("Log out (disconnect this number)",
                      on_click=do_logout).props("flat color=negative")
        elif state == "SCAN_QR_CODE":
            ui.label("Scan with WhatsApp on your phone"
                     " (Linked devices → Link a device).").classes("text-sm")
            png = waha.get_qr_png(url, key, session)
            if png:
                import base64
                ui.image("data:image/png;base64,"
                         + base64.b64encode(png).decode()).classes("w-64 h-64")
            else:
                ui.label("QR is being generated — press Refresh in a few seconds.").classes("text-sm")
            ui.button("Refresh QR", on_click=refresh_qr)
        elif state in ("STOPPED", "FAILED"):
            ui.label(f"Session '{session}' is {state}.").classes("text-sm")
            ui.button("Start session — show the QR", on_click=do_start)
        elif state is None and err and "does not exist" in err:
            ui.label(f"No WAHA session '{session}' yet.").classes("text-sm")
            ui.button("Create session + show the QR", on_click=do_create_start)
        else:
            ui.label(err or "WAHA is not reachable — start it first.").classes("text-sm")
            ui.label("docker run -d --name waha -p 3000:3000 "
                     "-e WAHA_API_KEY=leadcrm-local-key "
                     "-v waha_sessions:/app/.sessions devlikeapro/waha").classes("text-xs text-gray-500")

    def refresh_qr():
        qr_area.clear()
        with qr_area:
            provider_now = (store.get_all_settings().get("wa_provider")
                            or "baileys")
            if provider_now == "baileys":
                refresh_qr_baileys()
            elif provider_now == "waha":
                refresh_qr_waha()
            else:
                ui.label("Cloud API has no QR login — it sends from your Meta"
                         " app's number. Pick Baileys above to link your own"
                         " WhatsApp here.").classes("text-sm")

    refresh_qr()
    # Keep the QR fresh while it is on screen: WhatsApp regenerates it
    # every ~20s, and the status flips to connected the moment he scans.
    qr_timer["timer"] = ui.timer(5.0, refresh_qr)

    # --- Cloud API ---
    ui.label("Official Cloud API").classes("text-xl font-bold mt-6")
    configured = bool(cfg["wa_phone_number_id"] and cfg["wa_token"])
    ui.label("Configured ✓ — first messages use an approved template" if configured
             else "Not configured — fill in the settings below. First messages use"
                  " an approved template (WhatsApp rule)."
             ).classes("mt-2 " + ("text-green-400" if configured else "text-orange-400"))
    ui.label("Webhook URL (set this in the Meta app dashboard, needs a public https URL):"
             " /webhook/whatsapp").classes("text-sm text-gray-500")

    def save_cloud():
        store.set_setting("wa_phone_number_id", num_id_in.value.strip())
        store.set_setting("wa_token", token_in.value.strip())
        store.set_setting("wa_template", template_in.value.strip() or "hello_world")
        store.set_setting("wa_verify_token", verify_in.value.strip() or "leadcrm-verify")
        ui.notify("Cloud API settings saved", type="positive")

    with ui.card().classes("w-full mt-2"):
        num_id_in = ui.input("Phone number ID", value=cfg["wa_phone_number_id"]).classes("w-full")
        token_in = ui.input("Access token", value=cfg["wa_token"],
                            password=True).classes("w-full")
        template_in = ui.input("Template name", value=cfg["wa_template"]).classes("w-64")
        verify_in = ui.input("Webhook verify token", value=cfg["wa_verify_token"]).classes("w-64")
        ui.label("Gap and daily cap live under “Sending limits” at the top"
                 " of this page — they apply to every provider."
                 ).classes("text-xs text-gray-500")
        ui.button("Save Cloud API settings", on_click=save_cloud)

    # --- Baileys (built-in) ---
    ui.label("Baileys — built-in WhatsApp (QR link, no second service)").classes("text-xl font-bold mt-6")
    ui.label("The default: this app runs its own WhatsApp gateway, so the QR"
             " login lives on this page and nothing else has to run. Sends"
             " plain text from the WhatsApp number you link. Same delay +"
             " daily cap as the Cloud API. This is the unofficial WhatsApp Web"
             " protocol — bulk cold messages can get the number banned, so keep"
             " volumes human. No calls, messaging only."
             ).classes("text-sm text-gray-500")

    def save_baileys():
        store.set_setting("wa_gateway_url", gw_url_in.value.strip()
                          or "http://127.0.0.1:8091")
        store.set_setting("wa_baileys_text", baileys_text_in.value)
        ui.notify("Baileys settings saved", type="positive")

    def disconnect():
        import requests as _rq
        gw = store.get_setting("wa_gateway_url") or "http://127.0.0.1:8091"
        try:
            _rq.post(f"{gw.rstrip('/')}/logout", timeout=10)
            ui.notify("WhatsApp unlinked — a fresh QR will appear", type="positive")
        except Exception as e:  # noqa: BLE001
            ui.notify(f"Could not reach the gateway: {e}", type="negative")

    with ui.card().classes("w-full mt-2"):
        gw_url_in = ui.input("Gateway URL", value=cfg["wa_gateway_url"]).classes("w-full")
        baileys_text_in = ui.textarea(
            "Message text ({name} = business name)",
            value=cfg["wa_baileys_text"]).classes("w-full")
        with ui.row().classes("gap-2"):
            ui.button("Save Baileys settings", on_click=save_baileys)
            ui.button("Disconnect WhatsApp", on_click=disconnect).props("color=negative")

    # --- WAHA ---
    ui.label("WAHA — your own WhatsApp via a self-hosted gateway").classes("text-xl font-bold mt-6")
    ui.label("Alternative provider. WAHA runs on this machine (Docker); its QR"
             " shows at the top of this page when you pick WAHA above — no"
             " separate dashboard to open. Same gap + daily cap as the other"
             " providers. Unofficial WhatsApp Web protocol — bulk cold"
             " messages can get the number banned, so keep volumes human."
             ).classes("text-sm text-gray-500")
    waha_status = ui.label("Checking WAHA…").classes("mt-2")

    def save_waha():
        store.set_setting("wa_waha_url", waha_url_in.value.strip()
                          or "http://127.0.0.1:3000")
        store.set_setting("wa_waha_api_key", waha_key_in.value.strip())
        store.set_setting("wa_waha_session", waha_session_in.value.strip()
                          or "default")
        ui.notify("WAHA settings saved", type="positive")

    with ui.card().classes("w-full mt-2"):
        waha_url_in = ui.input("WAHA URL", value=cfg["wa_waha_url"]).classes("w-full")
        waha_key_in = ui.input("WAHA API key (same as WAHA_API_KEY)",
                               value=cfg["wa_waha_api_key"], password=True).classes("w-full")
        waha_session_in = ui.input("WAHA session", value=cfg["wa_waha_session"]).classes("w-64")
        ui.button("Save WAHA settings", on_click=save_waha)

    # --- WAHA webhook — replies + delivery/read land in the Inbox ---
    ui.label("WAHA webhook — replies land in the Inbox").classes("text-xl font-bold mt-6")
    ui.label("WAHA runs in Docker, so it cannot reach 127.0.0.1 on this"
             " machine — the webhook URL uses this machine's LAN address."
             " Register it once per session; the app listens on 0.0.0.0.").classes("text-sm text-gray-500")

    def _lan_ip():
        import socket
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            s.close()
            return ip
        except Exception:
            return "127.0.0.1"

    wh_url = (f"http://{_lan_ip()}:"
              f"{os.environ.get('LEADCRM_PORT', '8090')}/webhook/waha")
    with ui.card().classes("w-full mt-2"):
        wh_in = ui.input("Webhook URL", value=wh_url).classes("w-full")

        def register_wh():
            url, key, session = waha_conn()
            ok, err = waha.set_webhooks(url, key, session, wh_in.value.strip())
            ui.notify("Webhook registered — replies will appear in the Inbox"
                      if ok else f"Could not register: {err}",
                      type="positive" if ok else "negative")

        ui.button("Register webhook in WAHA", on_click=register_wh)

    # --- Message templates (rotate per niche, so contacts never get identical text) ---
    ui.label("Message templates — one niche's sends rotate through that niche's"
             " active templates").classes("text-xl font-bold mt-6")
    ui.label("Placeholders: {name} or {business} = business name,"
             " {area} = area, {city} = city. Only used by the plain-text"
             " providers (WAHA / Baileys) — the Cloud API uses its own"
             " approved template name.").classes("text-sm text-gray-500")
    tpl_list = ui.column().classes("w-full mt-2")

    def refresh_templates():
        tpl_list.clear()
        with tpl_list:
            rows = templates.list_templates()
            if not rows:
                ui.label("No templates yet — add the first one below."
                         " Until then, sends use the single legacy text.").classes("text-sm")
            for t in rows:
                with ui.card().classes("w-full"):
                    with ui.row().classes("items-center justify-between w-full"):
                        ui.label(f"{t['name']} [{t.get('niche') or 'general'}]"
                                 f"{'' if t['active'] else ' (paused)'}").classes("font-bold")
                        with ui.row().classes("gap-2"):
                            ui.button("Pause" if t["active"] else "Resume",
                                      on_click=lambda t=t: (
                                          templates.set_template_active(
                                              t["id"], not t["active"]),
                                          refresh_templates())).props("flat dense")
                            ui.button("Delete", on_click=lambda t=t: (
                                templates.delete_template(t["id"]),
                                refresh_templates())).props("flat dense color=negative")
                    ui.label(t["body"]).classes("text-sm")

    def add_template():
        tid = templates.add_template(tpl_name_in.value, tpl_body_in.value,
                                     niche=tpl_niche_in.value or "")
        if not tid:
            ui.notify("Give the template a name and a message", type="warning")
            return
        tpl_name_in.value = ""
        tpl_body_in.value = ""
        ui.notify(f"Template saved (#{tid})", type="positive")
        refresh_templates()

    # Niche options: the two products first, then any niche he saved.
    niche_options = {"": "General (all niches)",
                     "pharmacy": "Pharmacy (Pharmacy OS)",
                     "mobile-repair": "Mobile repair (FixPoint)"}
    for n in store.list_niches():
        key = (n.get("niche") or "").strip().lower()
        if key and key not in niche_options:
            niche_options[key] = n.get("name") or key
    with ui.card().classes("w-full mt-2"):
        tpl_name_in = ui.input("Template name (e.g. intro-pharmacy)").classes("w-64")
        tpl_niche_in = ui.select(niche_options, value="",
                                 label="Niche — which leads get this message").classes("w-80")
        tpl_body_in = ui.textarea(
            "Message text — {name} = business name, {area}, {city}",
            value="Hello {name}! We make software for pharmacies and shops"
                  " in Bangladesh. Would you like a quick demo?").classes("w-full")
        ui.button("Add template", on_click=add_template)
    refresh_templates()

    ui.label("Outbox — every message (queued / sent / failed)").classes("text-xl font-bold mt-6")
    ui.label("This is where you manage the messages: what was sent, what is"
             " still waiting, and what failed (with the reason). The Message"
             " column shows the exact text that goes out.").classes("text-sm text-gray-500")
    outbox = ui.table(
        columns=[
            {"name": "id", "label": "ID", "field": "id"},
            {"name": "business_name", "label": "Business", "field": "business_name"},
            {"name": "phone_normalized", "label": "Phone", "field": "phone_normalized"},
            {"name": "template", "label": "Template", "field": "template"},
            {"name": "message", "label": "Message", "field": "message"},
            {"name": "status", "label": "Status", "field": "status"},
            {"name": "held", "label": "Held?", "field": "held"},
            {"name": "attempts", "label": "Tries", "field": "attempts"},
            {"name": "error", "label": "Error", "field": "error"},
            {"name": "created_at", "label": "Queued", "field": "created_at"},
        ],
        rows=[], row_key="id", pagination=15).classes("w-full mt-2")

    def do_cancel_outbox():
        try:
            oid = int((ob_id_in.value or "").strip())
        except ValueError:
            ui.notify("Enter an Outbox ID first", type="warning")
            return
        if store.cancel_outbox(oid):
            ui.notify(f"Outbox #{oid} cancelled — it will not send", type="positive")
        else:
            ui.notify(f"Outbox #{oid} is not queued (already sent?)", type="warning")
        refresh()

    def do_retry_outbox():
        try:
            oid = int((ob_id_in.value or "").strip())
        except ValueError:
            ui.notify("Enter an Outbox ID first", type="warning")
            return
        if store.retry_outbox(oid):
            ui.notify(f"Outbox #{oid} re-queued — it will send next", type="positive")
        else:
            ui.notify(f"Outbox #{oid} is not failed/cancelled", type="warning")
        refresh()

    with ui.row().classes("gap-2 mt-2 items-center"):
        ob_id_in = ui.input("Outbox ID").classes("w-28")
        ui.button("Cancel queued", on_click=do_cancel_outbox)
        ui.button("Retry failed", on_click=do_retry_outbox)
        ui.button("Approve held", on_click=lambda: (
            ui.notify("Approved" if store.approve_outbox(
                int(ob_id_in.value or 0)) else "Nothing held with that ID"),
            refresh()))
        ui.button("Approve all held", on_click=lambda: (
            ui.notify(f"Approved {store.approve_all_held()} held "
                      "message(s)"), refresh()))
    ui.label("Cancel stops a queued message before it sends; Retry re-queues"
             " a failed one.").classes("text-xs text-gray-500")

    def refresh():
        try:
            rows = store.list_outbox(limit=100)
            for r in rows:
                tpl = templates.get_template_by_name(r.get("template") or "")
                r["message"] = (templates.render_template(tpl["body"], r)
                                if tpl else (r.get("template") or ""))
            outbox.rows = rows
            outbox.update()
            # WAHA status (only shown when WAHA is the provider)
            _cfg = store.get_all_settings()
            _state, _err = waha.session_status(
                _cfg.get("wa_waha_url") or waha.DEFAULT_URL,
                _cfg.get("wa_waha_api_key") or "",
                _cfg.get("wa_waha_session") or waha.DEFAULT_SESSION)
            if _state == "WORKING":
                waha_status.text = "WAHA connected ✓ — ready to send"
            elif _state == "SCAN_QR_CODE":
                waha_status.text = ("WAHA is waiting for a QR scan — pick WAHA"
                                    " above and scan the QR at the top of this page")
            elif _state:
                waha_status.text = f"WAHA session is {_state}"
            else:
                waha_status.text = _err or "WAHA not reachable"
            waha_status.update()
        except Exception:
            pass

    ui.timer(3.0, refresh)
    refresh()


@ui.page("/logs")
def logs_page():
    layout("Logs", "What the app and the scraper have been doing.")

    ui.label("Scrape job logs").classes("text-xl font-bold mt-4")
    job_sel = ui.select([], label="Job").classes("w-96")
    job_log = ui.textarea("Job log").props("readonly autogrow").classes("w-full")

    ui.label("Backend log (this app's stdout)").classes("text-xl font-bold mt-6")
    ui.label(f"Reading: {LOG_FILE}").classes("text-sm text-gray-500")
    app_log = ui.textarea("App log").props("readonly autogrow").classes("w-full")

    def refresh():
        try:
            jobs = store.list_jobs(limit=20)
            options = {f"#{j['id']} {j['query']} in {j.get('city') or ''} "
                       f"({j['status']})": j["id"] for j in jobs}
            job_sel.options = options
            job_sel.update()
            if jobs and not job_sel.value:
                job_sel.value = list(options.values())[0]
            if job_sel.value:
                j = store.get_job(job_sel.value)
                if j:
                    job_log.value = j.get("log") or "(no log lines yet)"
            job_log.update()
            try:
                with open(LOG_FILE, errors="replace") as f:
                    lines = f.readlines()
                app_log.value = "".join(lines[-120:]) or "(empty)"
            except FileNotFoundError:
                app_log.value = f"Log file not found: {LOG_FILE}"
            except Exception as e:  # noqa: BLE001
                app_log.value = f"Cannot read log: {e}"
            app_log.update()
        except Exception:
            pass

    ui.timer(3.0, refresh)
    refresh()


# ---------- Inbox ----------

OUTCOME_LABELS = {"": "All", "converted": "Converted", "closed": "Closed",
                  "wont_take": "Won't take"}


@ui.page("/inbox")
def inbox_page():
    layout("Inbox", "Every conversation in one place — read and reply here.")
    from leadcrm import inbox as inbox_svc

    selected = {"lead_id": None}

    def export_conversations():
        rows = store.list_all_messages(limit=5000)
        if not rows:
            ui.notify("No conversations to export yet", type="warning")
            return
        ui.download(export_svc.messages_to_csv(rows).encode("utf-8"),
                    f"conversations-{export_svc.today_stamp()}.csv")
        ui.notify(f"Exported {len(rows)} message(s)", type="positive")

    with ui.row().classes("items-end gap-2 mt-2"):
        outcome_sel = ui.select(OUTCOME_LABELS, value="", label="Outcome").classes("w-48")
        search_in = ui.input("Search name / phone / message").classes("w-64")
        ui.button("Filter", on_click=lambda: render())
        ui.button("Export all (CSV)", on_click=export_conversations).props("flat")

    threads_col = ui.column().classes("w-full mt-2")
    thread_pane = ui.column().classes("w-full mt-2")

    def render_threads():
        threads_col.clear()
        with threads_col:
            threads = store.list_threads(
                outcome=outcome_sel.value or "",
                search=search_in.value or "")
            if not threads:
                ui.label("No conversations yet — replies arrive here once"
                         " someone answers a WhatsApp message.").classes("text-sm text-gray-500")
            for t in threads:
                with ui.card().classes("w-full cursor-pointer").on(
                        "click", lambda t=t: select_thread(t["id"])):
                    with ui.row().classes("items-center justify-between w-full"):
                        ui.label(t["business_name"]).classes("font-bold")
                        ui.label((t.get("outcome") or "").replace(
                            "wont_take", "won't take")).classes(
                            "text-xs " + ("text-green-400" if t.get("outcome") == "converted"
                                          else "text-gray-400"))
                    ui.label(f"{'← ' if t.get('last_direction') == 'in' else '→ '}"
                             f"{(t.get('last_body') or '')[:90]}").classes("text-sm text-gray-400")
                    ui.label(f"{t.get('phone_raw') or ''} · {t.get('last_at') or ''}"
                             ).classes("text-xs text-gray-500")

    def select_thread(lead_id):
        selected["lead_id"] = lead_id
        render_thread()

    def render_thread():
        thread_pane.clear()
        lead_id = selected["lead_id"]
        if not lead_id:
            with thread_pane:
                ui.label("Pick a conversation on the left.").classes("text-sm text-gray-500")
            return
        lead, _events = store.get_lead(lead_id)
        if not lead:
            return
        with thread_pane:
            ui.label(lead["business_name"]).classes("text-xl font-bold")
            ui.label(f"{lead.get('phone_raw') or ''} · {lead.get('city') or ''} · "
                     f"status: {lead['status']} · stage: "
                     f"{lead.get('pipeline_stage') or 'new'}").classes("text-sm text-gray-500")
            for m in store.list_messages(lead_id):
                with ui.row().classes("w-full"):
                    with ui.card().classes(
                            "max-w-[80%] " + ("bg-teal-900 self-end" if m["direction"] == "out"
                                              else "bg-gray-800 self-start")):
                        ui.label(m["body"]).classes("text-sm")
                        ui.label(f"{m['created_at']} · {m['status']}"
                                 ).classes("text-xs text-gray-400")
            reply_in = ui.textarea("Reply…").classes("w-full mt-2")

            def send_reply():
                ok, err = inbox_svc.send_direct(lead_id, reply_in.value)
                if ok:
                    reply_in.value = ""
                    ui.notify("Reply sent", type="positive")
                else:
                    ui.notify(err or "Could not send", type="negative")
                render_thread()

            def set_outcome(value):
                store.update_lead(lead_id, outcome=value)
                ui.notify(f"Marked as {OUTCOME_LABELS[value] or 'no outcome'}",
                          type="positive")
                render_threads()
                render_thread()

            with ui.row().classes("gap-2 mt-2"):
                ui.button("Send reply", on_click=send_reply).props("color=primary")
                ui.button("Refresh", on_click=render_thread)
                ui.button("Converted", on_click=lambda: set_outcome("converted"))
                ui.button("Closed", on_click=lambda: set_outcome("closed"))
                ui.button("Won't take", on_click=lambda: set_outcome("wont_take"))
                ui.button("Clear mark", on_click=lambda: set_outcome("")).props("flat")

    def render():
        render_threads()
        render_thread()

    render()
    # Only the thread list auto-refreshes — rebuilding the open thread
    # would wipe a reply being typed. Refresh it with its own button.
    ui.timer(5.0, render_threads)


# ---------- Contacts ----------

CONTACT_COLUMNS = [
    {"name": "id", "label": "ID", "field": "id"},
    {"name": "business_name", "label": "Name", "field": "business_name"},
    {"name": "phone_raw", "label": "Phone", "field": "phone_raw"},
    {"name": "tags", "label": "Tags", "field": "tags"},
    {"name": "pipeline_stage", "label": "Stage", "field": "pipeline_stage"},
    {"name": "outcome", "label": "Outcome", "field": "outcome"},
    {"name": "city", "label": "City", "field": "city"},
    {"name": "niche", "label": "Niche", "field": "niche"},
    {"name": "status", "label": "Status", "field": "status"},
]


@ui.page("/contacts")
def contacts_page():
    layout("Contacts", "People and businesses you added by hand or from a scrape.")
    ui.label("Every contact in one place — scraped leads and people you"
             " added by hand. Click a row to edit, tag, move or delete.").classes("text-sm text-gray-500")

    with ui.row().classes("items-end gap-2 mt-2"):
        search_in = ui.input("Search name / phone / tag").classes("w-64")
        stage_sel = ui.select([""] + store.PIPELINE_STAGES, value="",
                              label="Stage").classes("w-48")
        outcome_sel = ui.select(OUTCOME_LABELS, value="",
                                label="Outcome").classes("w-48")
        ui.button("Search", on_click=lambda: refresh())

    with ui.row().classes("items-center gap-2 mt-2"):
        ui.label("Export the filtered contacts:").classes("text-sm text-gray-500")
        ui.button("CSV", on_click=lambda: export_contacts("csv")).props("flat dense")
        ui.button("Excel", on_click=lambda: export_contacts("xlsx")).props("flat dense")
        ui.button("JSON", on_click=lambda: export_contacts("json")).props("flat dense")

    def filtered_rows():
        q = (search_in.value or "").strip().lower()
        rows = store.get_leads(limit=5000)
        if q:
            rows = [r for r in rows
                    if q in (r.get("business_name") or "").lower()
                    or q in (r.get("phone_raw") or "").lower()
                    or q in (r.get("tags") or "").lower()]
        if stage_sel.value:
            rows = [r for r in rows
                    if (r.get("pipeline_stage") or "new") == stage_sel.value]
        if outcome_sel.value:
            rows = [r for r in rows
                    if (r.get("outcome") or "") == outcome_sel.value]
        return rows

    def export_contacts(kind):
        rows = filtered_rows()
        if not rows:
            ui.notify("Nothing to export — no contacts match these filters",
                      type="warning")
            return
        stamp = export_svc.today_stamp()
        if kind == "csv":
            ui.download(export_svc.leads_to_csv(rows).encode("utf-8"),
                        f"contacts-{stamp}.csv")
        elif kind == "xlsx":
            ui.download(export_svc.leads_to_xlsx(rows),
                        f"contacts-{stamp}.xlsx")
        else:
            ui.download(export_svc.leads_to_json(rows).encode("utf-8"),
                        f"contacts-{stamp}.json")
        ui.notify(f"Exported {len(rows)} contact(s) as {kind.upper()}",
                  type="positive")

    table = ui.table(columns=CONTACT_COLUMNS, rows=[], row_key="id",
                     pagination=15).classes("w-full mt-2")

    def refresh():
        table.rows = filtered_rows()[:500]
        table.update()

    def open_contact(e):
        row = None
        for a in (e.args or []):
            if isinstance(a, dict) and "id" in a:
                row = a
                break
        if not row:
            return
        lead, _events = store.get_lead(row["id"])
        if not lead:
            return

        def save():
            ok, err = store.edit_lead(
                lead["id"],
                business_name=(name_in.value or "").strip() or lead["business_name"],
                phone_raw=(phone_in.value or "").strip(),
                city=(city_in.value or "").strip(),
                niche=(niche_in.value or "").strip(),
                email=(email_in.value or "").strip(),
                website=(web_in.value or "").strip())
            if not ok:
                ui.notify(err or "Could not save", type="warning")
                return
            store.update_lead(lead["id"], status=status_in.value,
                              pipeline_stage=stage_in.value,
                              outcome=outcome_in.value,
                              tags=tags_in.value)
            ui.notify("Saved", type="positive")
            dlg.close()
            refresh()

        def do_delete():
            if store.delete_lead(lead["id"]):
                ui.notify("Contact deleted", type="positive")
            dlg.close()
            refresh()

        with ui.dialog() as dlg:
            with ui.card().classes("w-[560px]"):
                ui.label(lead["business_name"]).classes("text-lg font-bold")
                with ui.grid(columns=2).classes("gap-2 w-full mt-2"):
                    name_in = ui.input("Name", value=lead["business_name"])
                    phone_in = ui.input("Phone", value=lead["phone_raw"] or "")
                    city_in = ui.input("City", value=lead["city"] or "")
                    niche_in = ui.input("Niche", value=lead["niche"] or "")
                    email_in = ui.input("Email", value=lead["email"] or "")
                    web_in = ui.input("Website", value=lead["website"] or "")
                    tags_in = ui.input("Tags (comma separated)",
                                       value=lead.get("tags") or "")
                with ui.row().classes("items-end gap-2 mt-2"):
                    status_in = ui.select(STATUSES, value=lead["status"]).classes("w-40")
                    stage_in = ui.select(store.PIPELINE_STAGES,
                                         value=lead.get("pipeline_stage") or "new").classes("w-40")
                    outcome_in = ui.select(OUTCOME_LABELS,
                                           value=lead.get("outcome") or "").classes("w-40")
                with ui.row().classes("gap-2 mt-3"):
                    ui.button("Save", on_click=save).props("color=primary")
                    ui.button("Delete", on_click=do_delete).props("color=negative flat")
                    ui.button("Close", on_click=dlg.close)
        dlg.open()

    table.on("row-click", open_contact)

    with ui.card().classes("w-full mt-4"):
        ui.label("Add a new contact").classes("font-bold")
        with ui.row().classes("gap-2 mt-2"):
            add_name = ui.input("Name *").classes("w-64")
            add_phone = ui.input("Phone (01XXXXXXXXX) *").classes("w-48")
            add_city = ui.input("City").classes("w-40")
            add_niche = ui.input("Niche").classes("w-48")
            add_tags = ui.input("Tags").classes("w-48")

        def add_contact():
            name = (add_name.value or "").strip()
            phone = normalize_bd_phone((add_phone.value or "").strip())
            if not name:
                ui.notify("Give the contact a name", type="warning")
                return
            if not phone:
                ui.notify("That phone number looks invalid — use 01XXXXXXXXX",
                          type="warning")
                return
            lid, is_new = store.upsert_lead({
                "business_name": name, "phone_raw": add_phone.value.strip(),
                "city": (add_city.value or "").strip(),
                "niche": (add_niche.value or "").strip(),
                "source": "manual"})
            if is_new:
                if add_tags.value.strip():
                    store.update_lead(lid, tags=add_tags.value.strip())
                try:
                    from leadcrm import inbox as _inbox
                    _inbox.on_new_lead(lid)
                except Exception:
                    pass
                ui.notify(f"Added {name}", type="positive")
            else:
                ui.notify("That phone is already in your contacts", type="warning")
            for w in (add_name, add_phone, add_city, add_niche, add_tags):
                w.value = ""
            refresh()

        ui.button("Add contact", on_click=add_contact).props("color=primary")
    refresh()


# ---------- Pipeline ----------

@ui.page("/pipeline")
def pipeline_page():
    layout("Pipeline", "Move leads through your sales steps, from new to closed.")
    ui.label("Where every lead stands — move a lead with the picker on"
             " its card.").classes("text-sm text-gray-500")

    cols = ui.row().classes("w-full gap-2 mt-2")

    def move_lead(lead_id, stage):
        if stage:
            store.update_lead(lead_id, pipeline_stage=stage)
            render()

    def render():
        cols.clear()
        leads = store.get_leads(limit=500)
        by_stage = {s: [] for s in store.PIPELINE_STAGES}
        for l in leads:
            by_stage.setdefault(l.get("pipeline_stage") or "new", []).append(l)
        with cols:
            for stage in store.PIPELINE_STAGES:
                with ui.card().classes("flex-1 min-w-[180px]"):
                    ui.label(f"{stage} ({len(by_stage[stage])})").classes("font-bold")
                    for l in by_stage[stage][:20]:
                        with ui.card().classes("w-full mt-2"):
                            ui.label(l["business_name"]).classes("font-bold text-sm")
                            ui.label(f"{l.get('phone_raw') or ''} · "
                                     f"{l.get('niche') or ''}").classes("text-xs text-gray-500")
                            if l.get("outcome"):
                                ui.label(l["outcome"].replace(
                                    "wont_take", "won't take")).classes("text-xs text-green-400")
                            sel = ui.select(
                                [""] + [s for s in store.PIPELINE_STAGES if s != stage],
                                value="", label="Move to").classes("w-full")
                            sel.on("change",
                                   lambda e, lid=l["id"]: move_lead(lid, e.value))
    render()
    ui.button("Refresh", on_click=render).classes("mt-2")


# ---------- Broadcasts ----------

@ui.page("/broadcasts")
def broadcasts_page():
    layout("Broadcasts", "Send one message to many leads at once.")
    ui.label("One message to many contacts — a broadcast queues one"
             " WhatsApp message per contact through the normal outbox,"
             " so the gap, the daily cap and the template rotation all"
             " still apply.").classes("text-sm text-gray-500")

    tpl_options = {t["name"]: t["name"]
                   for t in templates.list_templates(active_only=True)}
    niche_options = {"": "All niches", "pharmacy": "Pharmacy (Pharmacy OS)",
                     "mobile-repair": "Mobile repair (FixPoint)"}
    for n in store.list_niches():
        key = (n.get("niche") or "").strip().lower()
        if key and key not in niche_options:
            niche_options[key] = n.get("name") or key

    with ui.card().classes("w-full mt-2"):
        name_in = ui.input("Broadcast name (e.g. pharmacy-expiry-nov)").classes("w-64")
        tpl_sel = ui.select(tpl_options, label="Template").classes("w-64")
        niche_sel = ui.select(niche_options, value="", label="Niche").classes("w-64")
        audience_lbl = ui.label("").classes("text-sm text-gray-500")

        def count_audience():
            rows = store.get_leads(niche=niche_sel.value or "", limit=2000)
            aud = [r for r in rows
                   if r.get("phone_normalized") and r.get("status") != "opted_out"]
            audience_lbl.text = f"Audience: {len(aud)} contacts with a phone number"

        def start():
            if not (name_in.value or "").strip():
                ui.notify("Give the broadcast a name", type="warning")
                return
            if not tpl_sel.value:
                ui.notify("Pick a template first", type="warning")
                return
            cfg = store.get_all_settings()
            ready, reason = whatsapp.is_ready(cfg)
            if not ready:
                ui.notify(reason, type="warning")
                return
            rows = store.get_leads(niche=niche_sel.value or "", limit=2000)
            aud = [r for r in rows
                   if r.get("phone_normalized") and r.get("status") != "opted_out"]
            if not aud:
                ui.notify("No contacts in this audience", type="warning")
                return
            bid = store.create_broadcast(name_in.value.strip(), tpl_sel.value,
                                         niche_sel.value or "", len(aud))
            q = store.enqueue_broadcast(bid, [r["id"] for r in aud], tpl_sel.value)
            ui.notify(f"Broadcast #{bid} started — {q} message(s) queued",
                      type="positive")
            refresh()

        with ui.row().classes("gap-2 mt-2"):
            ui.button("Count audience", on_click=count_audience)
            ui.button("Start broadcast", on_click=start).props("color=primary")

    blist = ui.column().classes("w-full mt-2")

    def refresh():
        for b in store.list_broadcasts():
            if b["status"] == "running":
                store.finish_broadcast_if_done(b["id"])
        blist.clear()
        with blist:
            rows = store.list_broadcasts()
            if not rows:
                ui.label("No broadcasts yet.").classes("text-sm text-gray-500")
            for b in rows:
                with ui.card().classes("w-full"):
                    with ui.row().classes("items-center justify-between w-full"):
                        ui.label(f"{b['name']} — {b['template']} "
                                 f"[{b.get('niche') or 'all'}]").classes("font-bold")
                        if b["status"] == "running":
                            ui.button("Stop", on_click=lambda b=b: (
                                store.stop_broadcast(b["id"]), refresh())
                                ).props("flat dense color=negative")
                    ui.label(f"status: {b['status']} · audience {b['audience']} · "
                             f"queued {b['queued']} · sent {b['sent']} · "
                             f"delivered {b['delivered']} · read {b['read_count']} · "
                             f"failed {b['failed']}").classes("text-sm")
    refresh()
    ui.timer(5.0, refresh)


# ---------- Automations ----------

@ui.page("/automations")
def automations_page():
    layout("Automations", "Rules that reply to, tag or move leads for you, automatically.")
    ui.label("Rules that act on their own: when a reply arrives, when a"
             " new lead is created, or when a reply contains a keyword.").classes("text-sm text-gray-500")
    ui.label("A reply rule answers with a template through the normal"
             " outbox — the gap and the daily cap still apply, and only"
             " the first matching reply rule answers each message.").classes("text-sm text-gray-500")

    rules_col = ui.column().classes("w-full mt-2")

    def refresh():
        rules_col.clear()
        with rules_col:
            rows = store.list_automations()
            if not rows:
                ui.label("No rules yet — add the first one below.").classes("text-sm")
            for r in rows:
                with ui.card().classes("w-full"):
                    with ui.row().classes("items-center justify-between w-full"):
                        desc = f"{r['name']} — {r['trigger']}"
                        if r["trigger"] == "keyword":
                            desc += f" '{r['keyword']}'"
                        desc += f" → {r['action']}"
                        if r["action"] == "reply_template":
                            desc += f" ({r['template']})"
                        elif r["action_value"]:
                            desc += f" ({r['action_value']})"
                        ui.label(desc).classes("font-bold")
                        with ui.row().classes("gap-2"):
                            ui.button("Pause" if r["active"] else "Resume",
                                      on_click=lambda r=r: (
                                          store.set_automation_active(
                                              r["id"], not r["active"]),
                                          refresh())).props("flat dense")
                            ui.button("Delete", on_click=lambda r=r: (
                                store.delete_automation(r["id"]),
                                refresh())).props("flat dense color=negative")
    with ui.card().classes("w-full mt-2"):
        ui.label("Add a rule").classes("font-bold")
        name_in = ui.input("Rule name (e.g. welcome-new-pharmacy)").classes("w-64")
        trig_sel = ui.select(
            {"inbound_message": "Any reply arrives",
             "new_lead": "A new lead is created",
             "keyword": "A reply contains a keyword"},
            value="inbound_message", label="When").classes("w-80")
        kw_in = ui.input("Keyword (only for the keyword trigger)").classes("w-64")
        tpl_sel = ui.select(
            {t["name"]: t["name"]
             for t in templates.list_templates(active_only=True)},
            label="Reply template").classes("w-64")
        act_sel = ui.select(
            {"reply_template": "Reply with template",
             "set_status": "Set lead status",
             "add_tag": "Add a tag"},
            value="reply_template", label="Then").classes("w-64")
        val_in = ui.input("Status or tag (for set-status / add-tag)").classes("w-64")

        def add_rule():
            rid = store.add_automation(
                name_in.value, trig_sel.value, keyword=kw_in.value,
                template=tpl_sel.value, action=act_sel.value,
                action_value=val_in.value)
            if rid:
                ui.notify(f"Rule saved (#{rid})", type="positive")
                refresh()
            else:
                ui.notify("Give the rule a name", type="warning")

        ui.button("Add rule", on_click=add_rule).props("color=primary")
    refresh()


# ---------- Analytics ----------

@ui.page("/analytics")
def analytics_page():
    layout("Analytics", "How many leads, messages and replies you have.")
    def export_report():
        ui.download(
            export_svc.analytics_to_csv(store.get_analytics()).encode("utf-8"),
            f"analytics-{export_svc.today_stamp()}.csv")
        ui.notify("Analytics report exported", type="positive")

    labels = {}
    with ui.row().classes("mt-2"):
        for key, label in [("recipients", "Recipients"), ("sent", "Sent"),
                           ("delivered", "Delivered"), ("read", "Read"),
                           ("replied", "Replied"), ("converted", "Converted")]:
            labels[key] = stat_card(label, 0)
    ui.button("Export report (CSV)", on_click=export_report).props("flat")

    with ui.row().classes("w-full mt-4 gap-4"):
        with ui.card().classes("flex-1"):
            ui.label("Messages by day — sent vs replied").classes("font-bold")
            msg_chart = ui.echart({
                "tooltip": {}, "legend": {"data": ["Sent", "Replied"]},
                "xAxis": {"type": "category", "data": []},
                "yAxis": {"type": "value"},
                "series": [{"name": "Sent", "type": "line", "data": []},
                           {"name": "Replied", "type": "line", "data": []}],
            }).classes("w-full h-56")
        with ui.card().classes("flex-1"):
            ui.label("Leads by pipeline stage").classes("font-bold")
            stage_chart = ui.echart({
                "tooltip": {},
                "xAxis": {"type": "category", "data": store.PIPELINE_STAGES},
                "yAxis": {"type": "value"},
                "series": [{"type": "bar", "data": [0] * len(store.PIPELINE_STAGES)}],
            }).classes("w-full h-56")

    outcome_lbl = ui.label("").classes("text-sm mt-4")

    def refresh():
        try:
            a = store.get_analytics()
            for k, lbl in labels.items():
                lbl.text = str(a.get(k, 0))
                lbl.update()
            days = store.get_messages_by_day(14)
            msg_chart.options["xAxis"]["data"] = [d for d, _, _ in days]
            msg_chart.options["series"] = [
                {"name": "Sent", "type": "line",
                 "data": [s for _, s, _ in days]},
                {"name": "Replied", "type": "line",
                 "data": [r for _, _, r in days]}]
            msg_chart.update()
            stage_chart.options["series"] = [
                {"type": "bar",
                 "data": [a["by_stage"].get(s, 0) for s in store.PIPELINE_STAGES]}]
            stage_chart.update()
            outcome_lbl.text = ("Outcomes — " + ", ".join(
                f"{k or 'none'}: {v}"
                for k, v in sorted(a["by_outcome"].items())))
            outcome_lbl.update()
        except Exception:
            pass

    refresh()
    ui.timer(5.0, refresh)


def main():
    store.init_db()
    # A scrape runs in a background thread, so it survives leaving any
    # page — but it does NOT survive an app restart. Any job whose row
    # still says 'running' has no live thread anymore: mark it stopped
    # with a plain note instead of showing a ghost 'running' job.
    job_runner.recover_stale()
    webhook.mount(fastapi_app)
    whatsapp.start_worker()
    # The built-in WhatsApp gateway (Baileys) only runs when Baileys is
    # the chosen provider. Starting it always meant a second automation
    # client hammering WhatsApp from the same machine even while WAHA
    # was the provider — that is how the WAHA session got force-logged
    # out on 2026-11-30.
    if (store.get_setting("wa_provider") or "baileys") == "baileys":
        threading.Thread(target=gateway.ensure_gateway,
                         daemon=True).start()
    # 0.0.0.0 by default: WAHA runs in Docker and must reach the
    # /webhook/waha URL on this machine's LAN address to deliver
    # replies. Override with LEADCRM_HOST=127.0.0.1 to lock it down.
    host = os.environ.get("LEADCRM_HOST", "0.0.0.0")
    port = int(os.environ.get("LEADCRM_PORT", "8090"))
    # Dark theme for the whole app — every page, sidebar and top bar.
    ui.run(host=host, port=port, title="Lead CRM", show=False, reload=False,
           dark=True)


if __name__ in ("__main__", "__mp_main__"):
    main()
