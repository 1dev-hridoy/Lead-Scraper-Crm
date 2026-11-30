"""Gap between bulk WhatsApp sends — selectable, never fixed.
"""
import random



GAP_OPTIONS = [
    ("30s", "30 seconds", 30),
    ("1m", "1 minute", 60),
    ("2m", "2 minutes", 120),
    ("3m", "3 minutes", 180),
    ("4m", "4 minutes", 240),
    ("5m", "5 minutes", 300),
    ("random", "Random (30s – 5min)", None),
]

RANDOM_MIN = 30
RANDOM_MAX = 300
DEFAULT_GAP = "random"

_VALUES = {v: s for v, _label, s in GAP_OPTIONS}


def is_valid(choice):
    return choice in _VALUES


def next_gap(choice, rng=None):
    """Seconds to wait before the next send.

    Fixed choice -> its seconds. 'random' -> uniform 30–300s.
    Unknown / legacy numeric values -> int seconds, else the default.
    """
    if choice == "random":
        return (rng or random).uniform(RANDOM_MIN, RANDOM_MAX)
    if choice in _VALUES and _VALUES[choice] is not None:
        return _VALUES[choice]
    try:
        return int(choice)
    except (TypeError, ValueError):
        return _VALUES[DEFAULT_GAP] if _VALUES[DEFAULT_GAP] else 60


def gap_label(choice):
    for v, label, _s in GAP_OPTIONS:
        if v == choice:
            return label
    return f"{choice}s"
