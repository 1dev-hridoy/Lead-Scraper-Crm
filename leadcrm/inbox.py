"""Inbox where WhatsApp conversations live
"""
import json

from . import store, templates, waha
from .phones import normalize_bd_phone

OPT_OUT_WORDS = {"stop", "unsubscribe", "opt out", "optout", "remove me",
                 "no more"}


def phone_from_chat_id(chat_id):
    """'8801919123456@c.us' / '9646…@lid' / '8801919123456' -> '+880…'
    or None (a LID has no phone number in it)."""
    if not chat_id:
        return None
    bare = str(chat_id).split("@")[0]
    return normalize_bd_phone(bare)


def record_inbound(phone, body, channel, wa_message_id=None,
                   notify_name=None):
    """A reply arrived. Save it, mark the lead replied, run the
    automations. Returns the lead id or None."""
    phone = normalize_bd_phone(phone) if phone else None
    if not phone:
        return None
    lead = store.find_lead_by_phone(phone)
    if not lead:
        lead_id, _ = store.upsert_lead({
            "business_name": (notify_name or "").strip() or phone,
            "phone_raw": phone, "source": "whatsapp-inbound"})
        lead, _ = store.get_lead(lead_id)
        if not lead:
            return None
    lead_id = lead["id"]
    text = (body or "").strip()
    store.save_message(lead_id, "in", text, wa_message_id=wa_message_id,
                       status="read", channel=channel)
    if text.lower() in OPT_OUT_WORDS:
        store.opt_out_lead(lead_id, f"replied: {text}")
        return lead_id
    store.add_event(lead_id, "message_replied", "whatsapp", text)
    with store._LOCK:
        with store._conn() as c:
            c.execute(
                "UPDATE leads SET status = 'replied',"
                " updated_at = datetime('now')"
                " WHERE id = ? AND status IN ('new','contacted')",
                (lead_id,),
            )
    _run_rules(lead, "inbound_message", text)
    _run_rules(lead, "keyword", text)
    return lead_id


def record_outbound(lead_id, body, wa_message_id=None, status="sent",
                    channel="waha"):
    """Record a message we sent. Returns the message id."""
    if wa_message_id is not None and not isinstance(wa_message_id, str):
        wa_message_id = str(wa_message_id)
    return store.save_message(lead_id, "out", body or "",
                              wa_message_id=wa_message_id, status=status,
                              channel=channel)


def mark_acked(wa_message_id, ack):
    """A delivery/read update from a webhook (WAHA message.ack).

    ack: 0 pending, 1 sent, 2 delivered, 3 read, -1 failed.
    """
    status = {0: "sent", 1: "sent", 2: "delivered", 3: "read",
              -1: "failed"}.get(ack, "sent")
    return store.mark_message_status(wa_message_id, status)


def on_new_lead(lead_id):
    """A lead was just created (scrape or manual add) — run the
    new-lead automations on it."""
    lead, _ = store.get_lead(lead_id)
    if not lead:
        return
    _run_rules(lead, "new_lead")


def _add_tag(lead, tag):
    tag = (tag or "").strip()
    if not tag:
        return
    tags = [t.strip() for t in (lead.get("tags") or "").split(",") if t.strip()]
    if tag not in tags:
        tags.append(tag)
        store.update_lead(lead["id"], tags=", ".join(tags))


def _run_rules(lead, trigger, text=""):
    """Run the active automations for one trigger. Returns True when an
    auto-reply was queued (only the first reply rule fires)."""
    replied = False
    for rule in store.list_automations(active_only=True):
        if rule["trigger"] != trigger:
            continue
        if trigger == "keyword":
            kw = (rule["keyword"] or "").strip().lower()
            if not kw or kw not in (text or "").lower():
                continue
        action = rule["action"]
        if action == "reply_template" and rule["template"]:
            if replied:
                continue
            store.enqueue_whatsapp(lead["id"], rule["template"],
                                   [lead["business_name"]])
            replied = True
        elif action == "set_status" and rule["action_value"]:
            store.update_lead(lead["id"], status=rule["action_value"])
        elif action == "add_tag" and rule["action_value"]:
            _add_tag(lead, rule["action_value"])
    return replied


def send_direct(lead_id, text):
    """Send a reply right now (from the Inbox page), through the
    configured provider — not through the outbox queue. Records the
    message and bumps the lead to 'contacted'. Returns (ok, error)."""
    from . import whatsapp

    lead, _ = store.get_lead(lead_id)
    if not lead or not lead.get("phone_normalized"):
        return False, "no phone number for this contact"
    if lead.get("status") == "opted_out":
        return False, "this contact opted out"
    cfg = store.get_all_settings()
    if store.get_stats()["sent_today"] >= int(cfg.get("wa_daily_cap") or 50):
        return False, "daily cap reached"
    provider = cfg.get("wa_provider") or "baileys"
    text = (text or "").strip()
    if not text:
        return False, "write a message first"
    wa_message_id = None
    if provider == "waha":
        base_url = cfg.get("wa_waha_url") or waha.DEFAULT_URL
        api_key = cfg.get("wa_waha_api_key") or ""
        session = cfg.get("wa_waha_session") or waha.DEFAULT_SESSION
        ready, reason = waha.is_ready(base_url, api_key, session)
        if not ready:
            return False, reason
        chat_id = waha.chat_id_from_phone(lead["phone_normalized"])
        ok, err, wa_message_id = waha.send_text(
            base_url, api_key, session, chat_id, text)
        via = "waha"
    elif provider == "baileys":
        gw = cfg.get("wa_gateway_url") or "http://127.0.0.1:8091"
        from . import gateway
        gateway.ensure_gateway(gw)
        if not (whatsapp.gateway_status(gw) or {}).get("connected"):
            return False, "WhatsApp is not linked — scan the QR on the WhatsApp page"
        from .phones import wa_id_from_phone
        ok, err = whatsapp.send_via_gateway(
            gw, wa_id_from_phone(lead["phone_normalized"]), text)
        via = "baileys"
    else:
        if not cfg.get("wa_phone_number_id") or not cfg.get("wa_token"):
            return False, "Cloud API is not configured"
        from .phones import wa_id_from_phone
        ok, err, wa_message_id = whatsapp.send_template_with_id(
            cfg["wa_phone_number_id"], cfg["wa_token"],
            wa_id_from_phone(lead["phone_normalized"]),
            cfg.get("wa_template") or "hello_world", [lead["business_name"]])
        via = "cloud api"
    if not ok:
        return False, err or "send failed"
    record_outbound(lead_id, text, wa_message_id=wa_message_id,
                    status="sent", channel=provider)
    store.add_event(lead_id, "message_sent", "whatsapp", f"{via} (direct reply)")
    with store._LOCK:
        with store._conn() as c:
            c.execute(
                "UPDATE leads SET status = 'contacted', contact_attempts ="
                " contact_attempts + 1, last_contacted_at = datetime('now')"
                " WHERE id = ? AND status = 'new'",
                (lead_id,),
            )
    return True, None
