"""Quit ▸ when helpers finish: no new work is handed out, helpers finish what they hold, then the app quits."""

from __future__ import annotations

import os
import threading
import time

from starlette.testclient import TestClient

from decompnet.app import agents, tools
from decompnet.app.engine import RomNetwork
from decompnet.app.server import build

from .test_helper_restart import reading, run


def test_claims_are_refused_while_quitting(tmp_path):
    net = RomNetwork(tmp_path / "d.db", tmp_path / "ws")
    agent, _ = net.local_agent("helper")
    net.quitting = time.time() + 60
    text = tools.HANDLERS["claim_function"](net, agent, "game")
    assert text.startswith(tools.QUITTING) and "You hold nothing now: end your session." in text


def test_an_api_helper_ends_once_it_holds_nothing(monkeypatch):
    monkeypatch.setattr(tools, "held", lambda _net, _agent: 0)

    def quitting(manager_net):
        manager_net.quitting = time.time() + 60
    original = agents.Manager._run_api

    def with_quitting(self, s, agent):
        quitting(self.net)
        return original(self, s, agent)
    monkeypatch.setattr(agents.Manager, "_run_api", with_quitting)
    sent, _feed, _s = run(monkeypatch, {}, reading(50))
    assert len(sent) == 1  # one reply, its tools run, and the session ends: nothing held


def quit_app(tmp_path, monkeypatch, busy: int):
    net = RomNetwork(tmp_path / "d.db", tmp_path / "ws")
    mcp, manager, security = build(net, tmp_path / ".decomp", 6510, "k")
    c = TestClient(mcp.streamable_http_app(transport_security=security, host="127.0.0.1"), base_url="http://127.0.0.1:6510")
    c.cookies.set("decomp_live", "k")
    exited, saved = threading.Event(), []
    monkeypatch.setattr(os, "_exit", lambda _code: exited.set())
    left = [busy]
    monkeypatch.setattr(manager, "busy", lambda: left[0])
    monkeypatch.setattr(manager, "running", lambda: [{"kind": "api", "slug": "game", "options": {}}])
    monkeypatch.setattr(manager, "persist", saved.append)
    return net, c, exited, left, saved


def test_quit_now_and_quit_when_finished(tmp_path, monkeypatch):
    net, c, exited, left, saved = quit_app(tmp_path, monkeypatch, busy=2)
    h = {"X-Decomp": "1"}
    assert c.get("/api/quit").json() == {"quitting": False, "waiting_for": 2, "seconds_left": 0}
    assert c.post("/api/quit", json={"when": "finished"}, headers=h).json() == {"ok": True, "waiting_for": 2}
    assert net.quitting and c.get("/api/quit").json()["waiting_for"] == 2
    time.sleep(1.5)
    assert not exited.is_set()  # still waiting for the two helpers
    left[0] = 0  # they finished what they held
    assert exited.wait(5) and saved == [[{"kind": "api", "slug": "game", "options": {}}]]  # they resume next launch


def test_quit_now_doesnt_wait(tmp_path, monkeypatch):
    net, c, exited, _left, saved = quit_app(tmp_path, monkeypatch, busy=2)
    assert c.post("/api/quit", json={}, headers={"X-Decomp": "1"}).json() == {"ok": True, "waiting_for": 0}
    assert exited.wait(5) and net.quitting is None and saved
