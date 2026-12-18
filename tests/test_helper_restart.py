"""When an API helper's conversation starts fresh, and the nudge before it (Agents & models, per endpoint)."""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import httpx
import pytest

from decompnet.app import agents, serverctx


class FakeManager:
    """What Manager._run_api uses, without a project: progress goes up when the model compiles or notes."""

    def __init__(self):
        self.done = 0
        self.net = SimpleNamespace(is_analysis=lambda _p: False, project_row=lambda _s: {}, fork_slug=lambda _s: None)

    def prompt(self, _s):
        return "decompile"

    def _progress(self, _agent_id):
        return self.done

    def _account(self, *_a):
        pass


def run(monkeypatch, options, script, writes=("compile_and_diff", "add_note")):
    """Run one session against a scripted model; returns (requests sent, feed lines, session)."""
    manager, sent = FakeManager(), []
    replies = iter(script)

    def call(_net, _agent, _slug, name, _args):
        if name in writes:
            manager.done += 1
        return "x" * 600  # a tool result of about 200 tokens

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/props"):
            return httpx.Response(404)
        sent.append(json.loads(request.content)["messages"])
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": None} | next(replies)}]})

    real = httpx.Client
    monkeypatch.setattr(agents.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(agents.tools, "call", call)
    monkeypatch.setattr(agents, "api_tool_schemas", lambda **_kw: [])
    s = agents.Session("api-t", "api", "Test", "game", "api-t", {"base_url": "https://example.test/v1", "model": "m",
                                                               "context_tokens": 4096} | options)
    s.stop = threading.Event()
    assert agents.Manager._run_api(manager, s, SimpleNamespace(id=1)) is True
    return sent, [e["text"] for e in s.feed], s


def reading(n):
    return [{"tool_calls": [{"id": str(k), "type": "function", "function": {"name": "get_function", "arguments": "{}"}}]}
            for k in range(n)]


def test_the_default_starts_fresh_after_80_messages_and_says_so(monkeypatch):
    sent, feed, _ = run(monkeypatch, {}, reading(100))
    assert len(sent) == 40  # system + task, then a reply and a result each time: 82 messages after the 40th
    assert feed[-1] == "starting fresh: the conversation reached 80 messages"
    assert not any(agents.NUDGE in str(m) for m in sent[-1])


def test_a_share_of_the_context_instead(monkeypatch):
    sent, feed, _ = run(monkeypatch, {"restart_mode": "context", "restart_percent": 50}, reading(100))
    assert feed[-1] == "starting fresh: the conversation reached 50% of the model's context"
    assert len(sent) < 15  # 2048 tokens of 4096 reached long before 80 messages


def test_the_nudge_asks_an_idle_session_once_then_gives_it_a_few_replies(monkeypatch):
    opts = {"restart_messages": 20, "nudge": True}
    sent, feed, _ = run(monkeypatch, opts, reading(100))
    nudged = next(i for i, req in enumerate(sent) if req[-1]["content"] == agents.NUDGE)
    assert len(sent) == nudged + agents.NUDGE_GRACE  # it answers the nudge, then gets the rest of its replies
    assert sum(req[-1]["content"] == agents.NUDGE for req in sent) == 1
    assert sum("asked the model to compile or note" in line for line in feed) == 1 and feed[-1].startswith("starting fresh")


def test_a_nudged_session_that_compiles_starts_fresh_right_away(monkeypatch):
    compile_now = [{"tool_calls": [{"id": "c", "type": "function", "function": {"name": "compile_and_diff",
                                                                                 "arguments": "{}"}}]}]
    sent, feed, _ = run(monkeypatch, {"restart_messages": 20, "nudge": True}, reading(10) + compile_now + reading(50))
    assert sent[-1][-1]["content"] == agents.NUDGE and len(sent) == 11  # nudged, compiled, done: its work is saved
    assert feed[-1].startswith("starting fresh")


def test_a_session_that_already_worked_isnt_nudged(monkeypatch):
    compile_first = [{"tool_calls": [{"id": "c", "type": "function", "function": {"name": "compile_and_diff",
                                                                                   "arguments": "{}"}}]}]
    sent, feed, _ = run(monkeypatch, {"restart_messages": 20, "nudge": True}, compile_first + reading(50))
    assert not any(req[-1]["content"] == agents.NUDGE for req in sent) and feed[-1].startswith("starting fresh")


def test_endpoint_settings_validate_and_reach_the_session():
    current: dict = {}
    serverctx.restart(current, {"restart_mode": "context", "restart_percent": "120", "restart_messages": "5",
                                "nudge": True})
    assert current == {"restart_mode": "context", "restart_percent": 95, "restart_messages": 20, "nudge": True}
    serverctx.restart(current, {"restart_percent": "", "nudge": False})
    assert "restart_percent" not in current and "nudge" not in current
    with pytest.raises(ValueError):
        serverctx.restart(current, {"restart_mode": "sometimes"})
    entry = agents.endpoint_entry({"provider": "custom", "base_url": "http://b/v1", "model": "m", **current})
    assert serverctx._session_options(entry)["restart_mode"] == "context"


def test_a_cleared_setting_stays_cleared_when_the_endpoint_is_taken_again():
    old = {"endpoint": "e1", "base_url": "http://b/v1", "model": "m", "nudge": True, "restart_percent": 60,
           "restart_mode": "context", "track": "asm"}
    entry = agents.endpoint_entry({"id": "e1", "provider": "custom", "base_url": "http://b/v1", "model": "m",
                                   "restart_mode": "messages"})
    now = serverctx.with_endpoint(old, entry)
    assert "nudge" not in now and "restart_percent" not in now and now["restart_mode"] == "messages"
    assert now["track"] == "asm"  # the launch's own choices stay


def test_a_running_helpers_next_conversation_takes_the_endpoint_as_it_is_now(monkeypatch):
    saved = {"id": "e1", "provider": "custom", "base_url": "https://example.test/v1", "model": "m",
             "context_tokens": 4096, "restart_messages": 20, "nudge": True}
    monkeypatch.setattr(FakeManager, "endpoint_now", lambda self, eid: agents.endpoint_entry(saved), raising=False)
    sent, _feed, s = run(monkeypatch, {"endpoint": "e1", "restart_messages": 80}, reading(100))
    assert s.options["restart_messages"] == 20 and s.options["nudge"] is True
    assert any(req[-1]["content"] == agents.NUDGE for req in sent)  # the new settings were the ones used
