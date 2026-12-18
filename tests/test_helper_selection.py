"""Local helper selection and on-disk project activity."""
import json
import os

import pytest

from decompnet.app.agents import Manager, Session
from decompnet.app.engine import RomNetwork


@pytest.fixture
def net(tmp_path):
    n = RomNetwork(tmp_path / "state.db", tmp_path)
    with n.store.tx() as db:
        db.execute("INSERT INTO projects(id,slug,root,config) VALUES(1,'p',?,?)",
                   (str(tmp_path), json.dumps({"kind": "fork", "ready": True, "platform": "nds"})))
        for name, size in (("big", 400), ("mid", 15), ("tiny", 6)):
            db.execute("INSERT INTO functions(project_id,name,size,n_insns,status,unit,meta) "
                       "VALUES(1,?,?,?,'open','unit',?)", (name, size * 4, size, json.dumps({"symbol": name})))
    try:
        yield n
    finally:
        n._pool.shutdown(wait=True)
        n.store.conn.close()


def test_selection_lifetime(net, tmp_path, monkeypatch):
    m = Manager(net, tmp_path, "")
    s = Session("a", "api", "helper", "p", "api-1", {"max_insns": 20, "claim_order": "hardest"})
    m.sessions[s.id] = s
    assert m.running()[0]["options"] == s.options

    def work(session, agent, token):
        assert m._left("p", 20) == 2
        assert net.claim_row(agent, "p")["name"] == "mid"
        assert net.claim_row(net.local_agent("api-2")[0], "p", strategy="hardest")["name"] == "big"

    monkeypatch.setattr(m, "_work", work)
    m._run(s)
    assert not net.claim_orders and not net.claim_limits


def test_batch_and_named_claims(net):
    a = net.local_agent("api-1")[0]
    net.claim_limits[a.id] = 6
    first = net.claim_row(a, "p")
    assert first["name"] == "tiny"
    assert not net._batch_more(a, net.project_row("p"), first, 2)
    b = net.local_agent("api-2")[0]
    net.claim_limits[b.id] = 6
    assert net.claim_row(b, "p") is None
    assert net.claim_row(b, "p", "big")["name"] == "big"
    assert net.claim_row(b, "p")["name"] == "big"


@pytest.mark.parametrize("options", [{"max_insns": x} for x in (0, -1, True, 3.5, "abc")] + [{"claim_order": "no"}])
def test_validation(net, tmp_path, options):
    with pytest.raises(ValueError):
        Manager(net, tmp_path, "").start("api", "p", options=options)


def test_recent_sources(net, tmp_path):
    paths = [f"{i}.c" for i in range(8)]
    for i, name in enumerate(paths):
        path = tmp_path / name
        path.touch()
        os.utime(path, (100 + i, 100 + i))
    if os.name != "nt":
        (tmp_path / "outside.c").symlink_to(tmp_path.parent / "other.c")
    units = [{"name": name, "metadata": {"source_path": name}}
             for name in [*paths, "7.c", "missing.c", "outside.c", "state.db"]]
    (tmp_path / "objdiff.json").write_text(json.dumps({"units": units}))
    assert [f["path"] for f in net.stats("p")["recent_sources"]] == paths[::-1][:6]
    os.utime(tmp_path / "0.c", (200, 200))
    assert net.stats("p")["recent_sources"][0] == {"path": "0.c", "modified": 200}


def test_untried_before_smaller_previous_attempt(net):
    with net.store.tx() as db:
        db.execute("UPDATE functions SET attempts=1 WHERE name='tiny'")
    a = net.local_agent("api-1")[0]
    assert net.claim_row(a, "p", strategy="untried")["name"] == "mid"


def test_size_limit_applies_to_project_priority(net):
    with net.store.tx() as db:
        db.execute("UPDATE projects SET config=?", (json.dumps({"priority": ["big", "mid"]}),))
    a = net.local_agent("api-1")[0]
    net.claim_limits[a.id] = 20
    assert net.claim_row(a, "p")["name"] == "mid"
