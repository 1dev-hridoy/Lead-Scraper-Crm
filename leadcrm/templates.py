"""message templates many of them, rotated so no two contacts in a row
get the identical text
"""
from . import store

PLACEHOLDERS = ("{name}", "{business}", "{area}", "{city}")


def list_templates(active_only=False, niche=None):
    with store._LOCK:
        with store._conn() as c:
            q = "SELECT * FROM templates"
            args = []
            conds = []
            if active_only:
                conds.append("active = 1")
            if niche is not None:
                conds.append("niche = ?")
                args.append(_norm_niche(niche))
            if conds:
                q += " WHERE " + " AND ".join(conds)
            q += " ORDER BY id"
            return [dict(r) for r in c.execute(q, args)]


def add_template(name, body, niche=""):
    name = (name or "").strip()
    body = (body or "").strip()
    niche = _norm_niche(niche)
    if not name or not body:
        return None
    with store._LOCK:
        with store._conn() as c:
            cur = c.execute(
                "INSERT INTO templates (name, body, niche) VALUES (?, ?, ?)",
                (name, body, niche),
            )
            return cur.lastrowid


def delete_template(template_id):
    with store._LOCK:
        with store._conn() as c:
            c.execute("DELETE FROM templates WHERE id = ?", (template_id,))


def set_template_active(template_id, active):
    with store._LOCK:
        with store._conn() as c:
            c.execute("UPDATE templates SET active = ? WHERE id = ?",
                      (1 if active else 0, template_id))


def get_template(template_id):
    with store._LOCK:
        with store._conn() as c:
            row = c.execute("SELECT * FROM templates WHERE id = ?",
                            (template_id,)).fetchone()
            return dict(row) if row else None


def get_template_by_name(name):
    with store._LOCK:
        with store._conn() as c:
            row = c.execute("SELECT * FROM templates WHERE name = ?",
                            (name,)).fetchone()
            return dict(row) if row else None


def render_template(body, lead):
    """Fill the placeholders from a lead dict. Unknown keys stay as-is."""
    lead = lead or {}
    name = lead.get("business_name") or ""
    return (
        (body or "")
        .replace("{name}", str(name))
        .replace("{business}", str(name))
        .replace("{area}", str(lead.get("area") or ""))
        .replace("{city}", str(lead.get("city") or ""))
    )


def _norm_niche(niche):
    """Niche keys are lowercase and trimmed, so 'Pharmacy' and
    'pharmacy' match the same templates."""
    return (niche or "").strip().lower()


def pick_template(offset=0, niche=None):
    """Next active template in rotation, or None when there is none.

    offset counts how many messages are already queued + sent, so
    bulk-enqueueing N leads rotates through the templates instead of
    giving all N the same one.

    When a niche is given, only that niche's active templates rotate;
    when the niche has none, the general (empty-niche) templates are
    the fallback — a pharmacy lead never gets a repair-shop message.
    """
    niche = _norm_niche(niche)
    active = list_templates(active_only=True, niche=niche) if niche else []
    if not active:
        active = list_templates(active_only=True, niche="")
    if not active:
        return None
    return active[int(offset or 0) % len(active)]
