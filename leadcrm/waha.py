"""WAHA (WhatsApp HTTP API) — the third WhatsApp provider
"""
import requests

DEFAULT_URL = "http://127.0.0.1:3000"
DEFAULT_SESSION = "default"


def chat_id_from_phone(normalized):
    """'+8801919123456' -> '8801919123456@c.us' (WAHA chat id)."""
    if not normalized:
        return None
    return normalized.lstrip("+") + "@c.us"


def build_send_text_payload(session, chat_id, text):
    """The exact JSON posted to POST /api/sendText (unit-tested)."""
    return {"session": session, "chatId": chat_id, "text": text}


def _headers(api_key):
    return {"X-Api-Key": api_key} if api_key else {}


def send_text(base_url, api_key, session, chat_id, text):
    """One POST /api/sendText.

    Returns (ok, error_or_None, message_id_or_None) — the message id
    is what the webhook's message.ack events refer to, so the inbox
    can show delivered / read per message.
    """
    try:
        r = requests.post(
            f"{(base_url or DEFAULT_URL).rstrip('/')}/api/sendText",
            headers=_headers(api_key),
            json=build_send_text_payload(session, chat_id, text),
            timeout=30,
        )
    except Exception as e:
        return False, f"network: {e}", None
    if r.status_code in (200, 201):
        mid = _message_id(r)
        return True, None, mid
    return False, f"HTTP {r.status_code}: {r.text}"[:400], None


def _message_id(response):
    """The sent message's id as a plain string, or None.

    WAHA's WEBJS engine returns the raw whatsapp-web.js message, where
    ``id`` is an OBJECT (``{"fromMe": ..., "id": "ABC",
    "_serialized": "true_..._ABC"}``), not a string. Passing that dict
    into a Postgres parameter raises ``can't adapt type 'dict'`` — which
    is exactly what made the outbox worker re-send one message every
    ~6 seconds on 2026-11-30: the send succeeded, the mark threw, the
    row stayed queued, the loop tried again. So: pull the serialized
    string out of a dict id, stringify a scalar id, and give up (None)
    on anything else.
    """
    try:
        data = response.json()
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    mid = data.get("id") or data.get("messageId")
    if isinstance(mid, dict):
        mid = mid.get("_serialized") or mid.get("id")
    if mid is None:
        return None
    if isinstance(mid, str):
        return mid
    try:
        return str(mid)
    except Exception:
        return None


def set_webhooks(base_url, api_key, session, webhook_url):
    """Point this WAHA session's webhooks at our app, so replies and
    delivery/read updates arrive at POST /webhook/waha.

    WAHA keeps the rest of the session config as-is: the current
    config is read first and preserved (WAHA's docs say to do this).
    Returns (ok, error_or_None).
    """
    try:
        cur = requests.get(
            f"{(base_url or DEFAULT_URL).rstrip('/')}/api/sessions/{session}",
            headers=_headers(api_key), timeout=10)
    except Exception as e: 
        
        
         # noqa: BLE001
        return False, f"network: {e}"
    if cur.status_code != 200:
        return False, f"HTTP {cur.status_code}: {cur.text}"[:400]
    try:
        cfg = (cur.json() or {}).get("config") or {}
    except Exception:
        cfg = {}
    cfg["webhooks"] = [{
        "url": webhook_url,
        "events": ["message", "message.ack", "session.status"],
    }]
    try:
        r = requests.put(
            f"{(base_url or DEFAULT_URL).rstrip('/')}/api/sessions/{session}",
            headers=_headers(api_key),
            json={"config": cfg}, timeout=10)
    except Exception as e:
        
        
          # noqa: BLE001
        return False, f"network: {e}"
    if r.status_code in (200, 201):
        return True, None
    return False, f"HTTP {r.status_code}: {r.text}"[:400]


def check_number_status(base_url, api_key, session, phone):
    """Is this phone number on WhatsApp?

    Returns True / False, or None when WAHA cannot be reached or the
    answer is unusable (caller decides: save unchecked, never crash).
    """
    digits = (phone or "").lstrip("+")
    if not digits:
        return None
    try:
        r = requests.get(
            f"{(base_url or DEFAULT_URL).rstrip('/')}/api/checkNumberStatus",
            headers=_headers(api_key),
            params={"session": session, "phone": digits},
            timeout=15,
        )
    except Exception:
        return None
    if r.status_code != 200:
        return None
    try:
        data = r.json()
    except Exception:
        return None
    if isinstance(data, dict) and "numberExists" in data:
        return bool(data["numberExists"])
    return None


def create_session(base_url, api_key, session):
    """POST /api/sessions {"name": session}. Returns (ok, error_or_None)."""
    try:
        r = requests.post(
            f"{(base_url or DEFAULT_URL).rstrip('/')}/api/sessions",
            headers=_headers(api_key),
            json={"name": session},
            timeout=10,
        )
    except Exception as e: 
        return False, f"network: {e}"
    if r.status_code in (200, 201):
        return True, None
    return False, f"HTTP {r.status_code}: {r.text}"[:400]


def start_session(base_url, api_key, session):
    """POST /api/sessions/{session}/start — moves it to SCAN_QR_CODE.
    Returns (ok, error_or_None)."""
    try:
        r = requests.post(
            f"{(base_url or DEFAULT_URL).rstrip('/')}/api/sessions/{session}/start",
            headers=_headers(api_key),
            timeout=10,
        )
    except Exception as e:
        return False, f"network: {e}"
    if r.status_code in (200, 201):
        return True, None
    return False, f"HTTP {r.status_code}: {r.text}"[:400]


def logout_session(base_url, api_key, session):
    """POST /api/sessions/{session}/logout — disconnects the linked
    number so another one can scan in. Returns (ok, error_or_None)."""
    try:
        r = requests.post(
            f"{(base_url or DEFAULT_URL).rstrip('/')}/api/sessions/{session}/logout",
            headers=_headers(api_key),
            timeout=10,
        )
    except Exception as e: 
        return False, f"network: {e}"
    if r.status_code in (200, 201):
        return True, None
    return False, f"HTTP {r.status_code}: {r.text}"[:400]


def get_qr_png(base_url, api_key, session):
    """GET /api/{session}/auth/qr — the raw QR PNG bytes, or None when
    the session is not waiting for a scan (or WAHA is down).

    WAHA answers with the PNG itself while the session is
    SCAN_QR_CODE, and with a JSON error otherwise — so PNG magic
    bytes are the check, not the status code.
    """
    try:
        r = requests.get(
            f"{(base_url or DEFAULT_URL).rstrip('/')}/api/{session}/auth/qr",
            headers=_headers(api_key),
            timeout=10,
        )
    except Exception:
        return None
    if r.status_code != 200:
        return None
    data = getattr(r, "content", b"") or b""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return data
    return None


def get_sessions(base_url, api_key):
    """GET /api/sessions -> list of session dicts, or None when down."""
    try:
        r = requests.get(
            f"{(base_url or DEFAULT_URL).rstrip('/')}/api/sessions",
            headers=_headers(api_key),
            timeout=5,
        )
    except Exception:
        return None
    if r.status_code != 200:
        return None
    try:
        data = r.json()
    except Exception:
        return None
    return data if isinstance(data, list) else None


def session_status(base_url, api_key, session):
    """(state, error) for one session: 'WORKING', 'SCAN_QR_CODE',
    'STOPPED', 'FAILED', or (None, reason) when WAHA is unreachable."""
    sessions = get_sessions(base_url, api_key)
    if sessions is None:
        return None, "WAHA is not reachable — is it running? (docker run devlikeapro/waha)"
    for s in sessions:
        if s.get("name") == session:
            return s.get("status"), None
    return None, f"session '{session}' does not exist yet — create it from the WhatsApp page"


def is_ready(base_url, api_key, session):
    """(ready, human-readable reason) for the WAHA provider."""
    state, err = session_status(base_url, api_key, session)
    if state == "WORKING":
        return True, f"WAHA connected (session '{session}')"
    if state == "SCAN_QR_CODE":
        return False, "WAHA is waiting for a QR scan — pick WAHA above and scan the QR at the top of the WhatsApp page"
    if state in ("STOPPED", "FAILED"):
        return False, f"WAHA session '{session}' is {state} — press Start session on the WhatsApp page"
    return False, err or "WAHA is not reachable"
