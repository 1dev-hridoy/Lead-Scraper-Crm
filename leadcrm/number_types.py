"""Number type — what kind of number a scrape should keep.
"""
from .phones import normalize_bd_phone

NUMBER_TYPES = [
    ("all", "All numbers"),
    ("mobile", "Mobile only (01…)"),
    ("whatsapp", "WhatsApp only (verified via WAHA)"),
]

_VALUES = {v for v, _ in NUMBER_TYPES}


def is_valid(choice):
    return choice in _VALUES


def is_mobile(phone_normalized):
    """True when the normalized number is a BD mobile."""
    return bool(phone_normalized)


def check_whatsapp(phone_normalized, waha_cfg):
    """Live WhatsApp check via WAHA.

    Returns True / False, or None when WAHA is unreachable (caller
    saves the lead unchecked). waha_cfg: (base_url, api_key, session).
    """
    if not phone_normalized:
        return False
    from . import waha
    base_url, api_key, session = waha_cfg
    return waha.check_number_status(base_url, api_key, session,
                                    phone_normalized)
