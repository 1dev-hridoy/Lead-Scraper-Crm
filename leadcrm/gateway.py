"""Built-in WhatsApp gateway — the wa-gateway (Baileys) subprocess.
"""
import os
import shutil
import subprocess
import time
from pathlib import Path
from urllib.parse import urlparse

import requests

DEFAULT_URL = "http://127.0.0.1:8091"
_STARTED = {"proc": None, "log": None}


def gateway_dir():
    return Path(__file__).resolve().parent.parent / "wa-gateway"


def is_installed():
    """True when the gateway's Node deps are present."""
    return (gateway_dir() / "node_modules" / "@whiskeysockets"
            / "baileys").exists()


def health(url=DEFAULT_URL):
    try:
        r = requests.get(f"{url.rstrip('/')}/health", timeout=5)
        return r.status_code == 200
    except Exception:
        return False


def _wait_healthy(url, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if health(url):
            return True
        time.sleep(1)
    return False


def ensure_gateway(url=DEFAULT_URL):
    """Make sure the gateway answers /health. Starts it if needed.

    Returns True when the gateway answers, False otherwise (not
    installed, no Node, or it would not come up). Never raises.
    """
    if health(url):
        return True
    if not is_installed():
        return False
    node = shutil.which("node")
    if not node:
        return False
    proc = _STARTED["proc"]
    if proc is not None and proc.poll() is None:
        return _wait_healthy(url)
    try:
        port = urlparse(url).port or 8091
        log = open(gateway_dir() / "gateway.log", "ab")
        _STARTED["proc"] = subprocess.Popen(
            [node, "server.js"],
            cwd=str(gateway_dir()),
            env={**os.environ, "WA_GATEWAY_PORT": str(port),
                 "WA_GATEWAY_HOST": "127.0.0.1"},
            stdout=log, stderr=subprocess.STDOUT,
            start_new_session=True)
        _STARTED["log"] = log
    except Exception:
        return False
    return _wait_healthy(url)


def stop_gateway():
    """Stop the gateway this module started (no-op if it never did)."""
    proc = _STARTED["proc"]
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
    if _STARTED["log"] is not None:
        try:
            _STARTED["log"].close()
        except Exception:
            pass
    _STARTED.update(proc=None, log=None)
