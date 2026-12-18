"""Bangladeshi mobile normalization — shared by scraper, importer and CRM."""
import re

from .countries import normalize_phone

BD_MOBILE = re.compile(r"^\+8801[3-9]\d{8}$")


def normalize_bd_phone(raw):
    """'01919-123456' / '+880 1919 123456' / '8801919123456' -> '+8801919123456'.

    Returns None when the value is not a usable BD mobile number.
    """
    if not raw:
        return None



    # number (a private-use char), which must not survive.
    d = re.sub(r"[^\d+]", "", str(raw).strip())
    if d.startswith("+880"):
        out = d
    elif d.startswith("880"):
        out = "+" + d
    elif d.startswith("01"):
        out = "+880" + d[1:]
    elif d.startswith("1") and len(d) == 10:
        out = "+880" + d
    else:
        return None
    return out if BD_MOBILE.match(out) else None


def normalize_phone_for(raw, code="BD"):
    return normalize_phone(raw, code)


def wa_id_from_phone(normalized):
    """WhatsApp Cloud API wants the number without '+': '8801919123456'."""
    return normalized.lstrip("+") if normalized else None
