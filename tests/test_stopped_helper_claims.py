"""A stopped helper leaves nothing "working": a tool call still on its way when Stop was pressed doesn't claim
functions after the helper released what it held, and what helpers held when the app last stopped is freed at startup
(before: the functions list showed a helper that no longer existed working on them, even after a relaunch)."""

import json
import time

import anyio
import pytest
from mcp import Client

from decompnet.app import agents, tools
from decompnet.app.engine import RomNetwork


def _net(tmp_path):
    net = RomNetwork(tmp_path / "app.db", tmp_path)
    with net.store.tx() as db:
        pid = db.execute("INSERT INTO projects(slug,name,description,arch,big_endian,root,config) VALUES(?,?,?,?,?,?,?)",
                         ("game", "Game", "", "ppc", 1, str(tmp_path), json.dumps({"kind": "rom"}))).lastrowid
        for name in ("f1", "f2"):
            db.execute("INSERT INTO functions(project_id,name,size,n_insns,status,unit) VALUES(?,?,?,?,?,?)",
                       (pid, name, 16, 4, "open", "a"))
    return net


def _held(net, agent) -> int:
    return net.store.must_one("SELECT COUNT(*) AS n FROM claims WHERE agent_id=?", agent.id)["n"]


def test_a_call_that_lands_after_stop_claims_nothing(tmp_path, monkeypatch):
    net = _net(tmp_path)
    agent, _ = net.local_agent("claude-3")
    manager = agents.Manager(net, tmp_path, "http://127.0.0.1:9/mcp")

    def claim_two(net, agent, slug):  # the batch claim that was on its way when Stop was pressed
        with net.store.tx() as db:
            for fid in (1, 2):
                db.execute("INSERT INTO claims VALUES(?,?,?,?)", (fid, agent.id, time.time(), time.time() + 1800))
        manager.stopped.add(agent.name)  # Stop pressed while it ran
        return "CLAIMED"

    monkeypatch.setitem(tools.HANDLERS, "project_info", claim_two)
    server = tools.build_mcp(net, lambda ctx: (agent, "game"), manager.accepts)

    async def call():
        async with Client(server) as client:
            return await client.call_tool("project_info", {})

    res = anyio.run(call)
    assert res.is_error and "stopped" in res.content[0].text
    assert _held(net, agent) == 0

    # and the next call is refused before it runs
    monkeypatch.setitem(tools.HANDLERS, "project_info", lambda *a, **k: pytest.fail("ran for a stopped helper"))
    res = anyio.run(call)
    assert res.is_error and "stopped" in res.content[0].text


def test_startup_frees_what_helpers_held_but_not_other_agents(tmp_path):
    net = _net(tmp_path)
    helper, _ = net.local_agent("claude-3")
    you, _ = net.local_agent("you")
    with net.store.tx() as db:
        db.execute("INSERT INTO claims VALUES(?,?,?,?)", (1, helper.id, time.time(), time.time() + 1800))
        db.execute("INSERT INTO claims VALUES(?,?,?,?)", (2, you.id, time.time(), time.time() + 1800))
    manager = agents.Manager(net, tmp_path, "http://127.0.0.1:9/mcp")
    assert manager.release_leftovers() == 1
    assert _held(net, helper) == 0 and _held(net, you) == 1
    assert agents.is_helper_name("api-12") and not agents.is_helper_name("alex.claude-1")
    assert not agents.is_helper_name("autopilot") and not agents.is_helper_name("claude-x")
