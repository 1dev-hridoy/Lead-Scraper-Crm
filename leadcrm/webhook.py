"""WhatsApp webhooks — mounted on the NiceGUI app's FastAPI server
"""
from fastapi import Request
from fastapi.responses import JSONResponse, PlainTextResponse

from . import inbox, store, whatsapp


async def verify(request: Request):
    p = request.query_params
    if (p.get("hub.mode") == "subscribe"
            and p.get("hub.verify_token") == store.get_setting("wa_verify_token")):
        return PlainTextResponse(p.get("hub.challenge", ""))
    return PlainTextResponse("forbidden", status_code=403)


async def receive(request: Request):
    try:
        data = await request.json()
    except Exception:
        return JSONResponse({"status": "ignored"})
    for entry in data.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            for msg in value.get("messages", []):
                if msg.get("type") == "text":
                    whatsapp.handle_incoming_text(
                        msg.get("from", ""),
                        msg.get("text", {}).get("body", ""))
            for st in value.get("statuses", []):


    
                mid = st.get("id")
                status = st.get("status")
                if mid and status in ("delivered", "read", "sent", "failed"):
                    store.mark_message_status(
                        mid, "read" if status == "read" else
                        "delivered" if status == "delivered" else "sent")
    return JSONResponse({"status": "ok"})


async def receive_waha(request: Request):
    """WAHA webhook: one POST per event."""
    try:
        data = await request.json()
    except Exception:
        return JSONResponse({"status": "ignored"})
    event = data.get("event")
    payload = data.get("payload") or {}
    if event == "message":
        if payload.get("fromMe"):


   
            return JSONResponse({"status": "ok"})
        body = payload.get("body") or ""


    
        if not body:
            body = (payload.get("caption") or "")
        chat_id = payload.get("from") or ""
        phone = inbox.phone_from_chat_id(chat_id)
        if not phone:


         
            phone = inbox.phone_from_chat_id(payload.get("fromAlt") or "")
        notify = ""
        try:
            notify = (payload.get("_data") or {}).get("notifyName") or ""
        except Exception:
            pass
        inbox.record_inbound(phone, body, "waha",
                             wa_message_id=payload.get("id"),
                             notify_name=notify)
    elif event == "message.ack":


     
        ack = payload.get("ack")
        if payload.get("id") is not None and isinstance(ack, int):
            inbox.mark_acked(payload.get("id"), ack)


   
    return JSONResponse({"status": "ok"})


def mount(fastapi_app):
    fastapi_app.add_api_route("/webhook/whatsapp", verify, methods=["GET"])
    fastapi_app.add_api_route("/webhook/whatsapp", receive, methods=["POST"])
    fastapi_app.add_api_route("/webhook/waha", receive_waha, methods=["POST"])
