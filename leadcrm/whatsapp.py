"""WhatsApp sending three providers, one outbox.
"""
import json
import threading
import time
from datetime import date

import requests

from . import gaps, gateway, store, templates, waha
from .phones import wa_id_from_phone

GRAPH = "https://graph.facebook.com/v19.0"
OPT_OUT_WORDS = {"stop", "unsubscribe", "opt out", "optout", "remove me", "no more"}

_worker_started = False
_worker_lock = threading.Lock()


def build_template_payload(phone_number_id, to_wa_id, template, params):
    """The exact JSON posted to the Cloud API (unit-tested, no network)."""
    body = {
        "messaging_product": "whatsapp",
        "to": to_wa_id,
        "type": "template",
        "template": {
            "name": template,
            "language": {"code": "en_US"},
        },
    }
    if params:
        body["template"]["components"] = [{
            "type": "body",
            "parameters": [{"type": "text", "text": str(p)} for p in params],
        }]
    return body


def send_template_with_id(phone_number_id, token, to_wa_id, template, params):
    """One Cloud API call. Returns (ok, error_or_None, message_id_or_None)
    — the id is what the webhook's status updates refer to."""
    try:
        r = requests.post(
            f"{GRAPH}/{phone_number_id}/messages",
            headers={"Authorization": f"Bearer {token}",
                     "Content-Type": "application/json"},
            json=build_template_payload(phone_number_id, to_wa_id, template, params),
            timeout=30,
        )
    except Exception as e: 


        return False, f"network: {e}", None
    if r.status_code in (200, 201):
        mid = None
        try:
            msgs = r.json().get("messages") or []
            if msgs:
                mid = msgs[0].get("id")
        except Exception:
            pass
        return True, None, mid
    try:
        detail = r.json().get("error", {}).get("message", r.text)
    except Exception:
        detail = r.text
    return False, f"HTTP {r.status_code}: {detail}"[:400], None


def send_template(phone_number_id, token, to_wa_id, template, params):
    """One Cloud API call. Returns (ok, error_or_None)."""
    ok, err, _mid = send_template_with_id(
        phone_number_id, token, to_wa_id, template, params)
    return ok, err


def render_baileys_text(template, params, cfg):
    """Plain-text message for the Baileys path. {name} = first param."""
    text = cfg.get("wa_baileys_text") or "Hello {name}!"
    if params:
        text = text.replace("{name}", str(params[0]))
    return text


def gateway_status(gateway_url):
    """GET {gateway}/status -> dict or None when unreachable."""
    try:
        r = requests.get(f"{gateway_url.rstrip('/')}/status", timeout=5)
        return r.json() if r.status_code == 200 else None
    except Exception:
        return None


def gateway_qr(gateway_url):
    """GET {gateway}/qr -> data URL string or None."""
    try:
        r = requests.get(f"{gateway_url.rstrip('/')}/qr", timeout=5)
        if r.status_code == 200:
            return r.json().get("qr")
    except Exception:
        pass
    return None


def gateway_logout(gateway_url):
    try:
        r = requests.post(f"{gateway_url.rstrip('/')}/logout", timeout=10)
        return r.status_code == 200
    except Exception:
        return False


def send_via_gateway(gateway_url, to_wa_id, text):
    """One POST /send to the Baileys gateway. Returns (ok, error_or_None)."""
    try:
        r = requests.post(
            f"{gateway_url.rstrip('/')}/send",
            json={"to": to_wa_id, "text": text}, timeout=30)
    except Exception as e: 


        
        return False, f"network: {e}"
    if r.status_code == 200:
        return True, None
    try:
        detail = r.json().get("error", r.text)
    except Exception:
        detail = r.text
    return False, f"HTTP {r.status_code}: {detail}"[:400]


def render_plain_text(template_name, params, cfg, lead):
    """Plain-text message for the Baileys / WAHA path.

    template_name is a stored message template (see templates.py) —
    its body is rendered with the lead ({name}, {business}, {area},
    {city}). Unknown name falls back to the legacy single text setting.
    """
    tpl = templates.get_template_by_name(template_name) if template_name else None
    if tpl:
        return templates.render_template(tpl["body"], lead)
    text = cfg.get("wa_baileys_text") or "Hello {name}!"
    if params:
        text = text.replace("{name}", str(params[0]))
    return text


def enqueue_with_rotation(lead_id):
    """Queue one WhatsApp message for a lead, picking the next message
    template in rotation (round-robin over the active templates).

    For the Cloud API the stored template name is the approved Meta
    template (wa_template setting) — rotation applies to the plain-text
    providers (Baileys / WAHA). Returns the outbox id or None.
    """
    cfg = store.get_all_settings()
    provider = cfg.get("wa_provider") or "baileys"
    lead, _ = store.get_lead(lead_id)
    niche = (lead or {}).get("niche") or ""
    if provider in ("baileys", "waha"):





        offset = store.count_outbox("queued") + store.get_stats()["sent_today"]
        tpl = templates.pick_template(offset, niche=niche)
        name = tpl["name"] if tpl else (cfg.get("wa_template") or "hello_world")
    else:
        name = cfg.get("wa_template") or "hello_world"
    params = [lead["business_name"]] if lead else []
    return store.enqueue_whatsapp(lead_id, name, params)


def is_ready(cfg):
    """(ready, human-readable reason) for the selected provider."""
    provider = cfg.get("wa_provider") or "baileys"
    if provider == "waha":
        return waha.is_ready(cfg.get("wa_waha_url") or waha.DEFAULT_URL,
                             cfg.get("wa_waha_api_key") or "",
                             cfg.get("wa_waha_session") or waha.DEFAULT_SESSION)
    if provider == "baileys":
        gw = cfg.get("wa_gateway_url") or "http://127.0.0.1:8091"
        gateway.ensure_gateway(gw)
        st = gateway_status(gw)
        if not st:
            return False, "Baileys gateway is not reachable — is wa-gateway installed? (run.sh installs it)"
        if not st.get("connected"):
            return False, "WhatsApp is not linked — scan the QR on the WhatsApp page"
        return True, f"Baileys connected as {st.get('user') or 'linked number'}"
    if not cfg.get("wa_phone_number_id") or not cfg.get("wa_token"):
        return False, "Cloud API is not configured — fill in the settings below"
    return True, "Cloud API configured"


def start_worker():
    """Start the outbox worker thread once (called from app startup)."""
    global _worker_started
    with _worker_lock:
        if _worker_started:
            return
        _worker_started = True
    threading.Thread(target=_worker_loop, daemon=True).start()


def _sent_today():
    return store.get_stats()["sent_today"]


def _worker_loop():
    while True:
        try:
            _pump_once()
        except Exception:




            # traceback has to be visible.
            import traceback
            traceback.print_exc()
        time.sleep(5)


def _pump_once():
    cfg = store.get_all_settings()
    provider = cfg.get("wa_provider") or "baileys"
    try:
        cap = int(cfg["wa_daily_cap"] or 50)
    except ValueError:
        cap = 50
    if _sent_today() >= cap:
        return
    rows = store.list_outbox(limit=50)




    row = next((r for r in reversed(rows) if r["status"] == "queued"
                and not r.get("held")), None)
    if not row:
        return
    lead, _ = store.get_lead(row["lead_id"])
    if not lead or lead["status"] == "opted_out" or not lead["phone_normalized"]:
        _mark(row["id"], "cancelled", "lead opted out / no phone")
        return
    to = wa_id_from_phone(lead["phone_normalized"])
    params = json.loads(row["params_json"] or "[]")
    wa_message_id = None
    sent_text = None
    if provider == "waha":
        base_url = cfg.get("wa_waha_url") or waha.DEFAULT_URL
        api_key = cfg.get("wa_waha_api_key") or ""
        session = cfg.get("wa_waha_session") or waha.DEFAULT_SESSION
        ready, _reason = waha.is_ready(base_url, api_key, session)
        if not ready:
            return  


        
        chat_id = waha.chat_id_from_phone(lead["phone_normalized"])
        sent_text = render_plain_text(row["template"], params, cfg, lead)
        ok, err, wa_message_id = waha.send_text(
            base_url, api_key, session, chat_id, sent_text)
        via = "waha"
    elif provider == "baileys":
        gw = cfg.get("wa_gateway_url") or "http://127.0.0.1:8091"
        gateway.ensure_gateway(gw)
        if not (gateway_status(gw) or {}).get("connected"):
            return 

        
        sent_text = render_plain_text(row["template"], params, cfg, lead)
        ok, err = send_via_gateway(gw, to, sent_text)
        via = "baileys"
    else:
        if not cfg["wa_phone_number_id"] or not cfg["wa_token"]:
            return
        ok, err, wa_message_id = send_template_with_id(
            cfg["wa_phone_number_id"], cfg["wa_token"], to, row["template"], params)
        via = "cloud api"
    if ok:
        _mark(row["id"], "sent", wa_message_id=wa_message_id)



        from . import inbox
        inbox.record_outbound(
            lead["id"], sent_text or row["template"],
            wa_message_id=wa_message_id, status="sent", channel=provider)
        store.add_event(lead["id"], "message_sent", "whatsapp",
                        f"{via}: {row['template']}" if via == "cloud api"
                        else via)
        with store._LOCK:
            with store._conn() as c:
                c.execute(
                    "UPDATE leads SET status = 'contacted', contact_attempts ="
                    " contact_attempts + 1, last_contacted_at = datetime('now')"
                    " WHERE id = ? AND status = 'new'",
                    (lead["id"],),
                )




        time.sleep(gaps.next_gap(cfg.get("wa_gap") or gaps.DEFAULT_GAP))
    else:
        attempts = row["attempts"] + 1
        status = "failed" if attempts >= 3 else "queued"
        _mark(row["id"], status, err, attempts=attempts)


def _mark(outbox_id, status, error=None, attempts=None, wa_message_id=None):



    if wa_message_id is not None and not isinstance(wa_message_id, str):
        wa_message_id = str(wa_message_id)
    with store._LOCK:
        with store._conn() as c:
            if status == "sent":
                c.execute(
                    "UPDATE outbox SET status='sent', sent_at=datetime('now'),"
                    " attempts = attempts + 1, wa_message_id = ? WHERE id = ?",
                    (wa_message_id, outbox_id))
            else:
                c.execute(
                    "UPDATE outbox SET status=?, error=?, attempts=? WHERE id = ?",
                    (status, error or "", attempts if attempts is not None else 0,
                     outbox_id),
                )


def handle_incoming_text(wa_id, text):
    """A reply arrived on the webhook. Returns the lead id or None.

    Now routed through the inbox service: the message is saved in the
    thread, the lead is created when it is a new number, and the
    automations run.
    """
    from . import inbox

    phone = "+" + wa_id if not wa_id.startswith("+") else wa_id
    return inbox.record_inbound(phone, text, "cloud api")
