"""Tests for the built-in WhatsApp gateway manager — no Node, no network.

Run:  python -m pytest tests/ -v
"""
import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from leadcrm import gateway, whatsapp  # noqa: E402


class _Resp:
    def __init__(self, status=200, payload=None):
        self.status_code = status
        self._payload = payload or {}

    def json(self):
        return self._payload


def test_health_ok(monkeypatch):
    monkeypatch.setattr(requests, "get", lambda *a, **k: _Resp(200))
    assert gateway.health() is True


def test_health_down(monkeypatch):
    def boom(*a, **k):
        raise requests.ConnectionError("down")
    monkeypatch.setattr(requests, "get", boom)
    assert gateway.health() is False


def test_ensure_false_when_not_installed(monkeypatch):
    monkeypatch.setattr(gateway, "is_installed", lambda: False)
    monkeypatch.setattr(gateway, "health",
                        lambda url=gateway.DEFAULT_URL: False)
    assert gateway.ensure_gateway() is False


def test_ensure_false_when_no_node(monkeypatch):
    monkeypatch.setattr(gateway, "is_installed", lambda: True)
    monkeypatch.setattr(gateway, "health",
                        lambda url=gateway.DEFAULT_URL: False)
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert gateway.ensure_gateway() is False


def test_ensure_starts_and_waits(monkeypatch, tmp_path):
    monkeypatch.setattr(gateway, "is_installed", lambda: True)
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/node")
    calls = {"n": 0}

    def fake_health(url=gateway.DEFAULT_URL):
        calls["n"] += 1
        return calls["n"] >= 2  # up on the second poll
    monkeypatch.setattr(gateway, "health", fake_health)
    monkeypatch.setattr(gateway, "gateway_dir", lambda: tmp_path)

    started = {}

    class FakeProc:
        def poll(self):
            return None

        def terminate(self):
            pass

        def wait(self, timeout=None):
            return 0

    def fake_popen(*a, **k):
        started["cmd"] = a[0]
        started["cwd"] = k.get("cwd")
        return FakeProc()

    monkeypatch.setattr("subprocess.Popen", fake_popen)
    assert gateway.ensure_gateway() is True
    assert started["cmd"] == ["/usr/bin/node", "server.js"]
    assert started["cwd"] == str(tmp_path)
    gateway.stop_gateway()


def test_is_ready_baileys_gateway_down(monkeypatch):
    monkeypatch.setattr(gateway, "ensure_gateway", lambda url: False)

    def boom(*a, **k):
        raise requests.ConnectionError("down")
    monkeypatch.setattr(requests, "get", boom)
    ok, reason = whatsapp.is_ready({"wa_provider": "baileys"})
    assert ok is False
    assert "not reachable" in reason


def test_is_ready_baileys_connected(monkeypatch):
    monkeypatch.setattr(gateway, "ensure_gateway", lambda url: True)
    monkeypatch.setattr(
        requests, "get",
        lambda *a, **k: _Resp(200, {"connected": True,
                                    "user": "8801912345678@s.whatsapp.net"}))
    ok, reason = whatsapp.is_ready({"wa_provider": "baileys"})
    assert ok is True
    assert "8801912345678" in reason
