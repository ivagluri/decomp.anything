"""One function's own compiler wins over its unit's and the project's, in every place that builds it."""

import json

import pytest

from decompnet.app.engine import RomNetwork
from decompnet.compiler import CompileResult
from decompnet.network import NetworkError
from decompnet.project import compiler_settings, function_compiler

CFG = {"compiler": {"toolchain": "ee-gcc-2.96", "flags": ["-O2"], "timeout": 20, "cmd": ["stale"],
                    "units": {"lib": {"flags": ["-O1"]}},
                    "functions": {"pinned": {"toolchain": "mwcc-ps2"}, "tuned": {"flags": ["-O3"]}}}}


def test_function_beats_unit_beats_project_default():
    assert compiler_settings(CFG, "game", "plain")["flags"] == ["-O2"]
    assert compiler_settings(CFG, "lib", "plain")["flags"] == ["-O1"]
    assert compiler_settings(CFG, "lib", "tuned")["flags"] == ["-O3"]
    assert compiler_settings(CFG, "game", None)["toolchain"] == "ee-gcc-2.96"
    assert compiler_settings(CFG, "game")["flags"] == ["-O2"]  # the unit-only call is unchanged


def test_another_toolchain_drops_the_command_and_flags_it_does_not_share():
    pinned = compiler_settings(CFG, "lib", "pinned")
    assert pinned["toolchain"] == "mwcc-ps2" and pinned["timeout"] == 20
    assert "cmd" not in pinned and "flags" not in pinned and "functions" not in pinned
    own = {"compiler": {**CFG["compiler"], "functions": {"x": {"toolchain": "mwcc-ps2", "flags": ["-O4,p"]}}}}
    assert compiler_settings(own, "game", "x")["flags"] == ["-O4,p"]
    assert CFG["compiler"]["flags"] == ["-O2"] and CFG["compiler"]["cmd"] == ["stale"]  # the config is untouched


def test_exports_record_only_functions_with_their_own_compiler():
    assert function_compiler(CFG, "game", "plain") is None
    assert function_compiler(CFG, "lib", "tuned") == {"toolchain": "ee-gcc-2.96", "flags": ["-O3"]}
    assert function_compiler(CFG, "lib", "pinned") == {"toolchain": "mwcc-ps2"}


def test_mwcc_ps2_is_offered_for_ps2_projects():
    from decompnet import toolchains
    from decompnet.app import platform

    tc = toolchains.get("mwcc-ps2")
    assert tc.platform == "PS2" and tc.requires == ["wibo"] and tc.proprietary
    assert platform.PLATFORM_COMPILERS["ps2"] == ["ee-gcc-2.96", "mwcc-ps2"]
    assert "mwcc-ps2" in platform.COMPILERS and "mwcc-ps2" in platform.SHORT_NAMES


def fixture_net(tmp_path):
    net = RomNetwork(tmp_path / "d.db", tmp_path)
    cfg = {"kind": "rom", "compiler": {"toolchain": "gcc-2.7.2-psx", "flags": ["-O2", "-G8"]}}
    with net.store.tx() as db:
        db.execute("INSERT INTO projects(id,slug,name,root,config) VALUES(1,'sample','sample',?,?)",
                   (str(tmp_path), json.dumps(cfg)))
        db.execute("INSERT INTO context_versions(project_id,version,header,created_at,unit) VALUES(1,1,'',0,'')")
        for name in ("a", "b"):
            db.execute("INSERT INTO functions(project_id,name,unit,size,n_insns,target,relocs,best_score,best_source) "
                       "VALUES(1,?,'main',8,2,?,'[]',1,'void f(void) {}')", (name, b"\0" * 8))
    return net


def test_a_function_override_is_compiled_with_and_invalidates_only_that_function(tmp_path, monkeypatch):
    net = fixture_net(tmp_path)
    seen = []

    def compile_now(proj, header, source):
        seen.append(json.loads(proj["config"])["compiler"]["flags"])
        return CompileResult(False, None, "syntax error")

    monkeypatch.setattr(net, "_compile", compile_now)
    net.set_function_compiler("sample", "b", flags=["-O1", "-G0"])
    assert net._function("a", "sample")["best_score"] == 1 and net._function("b", "sample")["best_score"] is None
    assert net.cfg(net._project("sample"))["compiler"]["functions"] == {"b": {"flags": ["-O1", "-G0"]}}
    agent, _ = net.local_agent("function-test")
    net.attempt(agent, "b", "bad source", "sample")
    assert seen[-1] == ["-O1", "-G0"]
    net.set_function_compiler("sample", "b")
    assert "functions" not in net.cfg(net._project("sample"))["compiler"]


@pytest.mark.parametrize("kwargs, why", [
    ({"function": "missing", "flags": []}, "unknown function"),
    ({"function": "a", "toolchain": "no-such-compiler"}, "no-such-compiler|unknown"),
    ({"function": "a", "flags": "-O2"}, "flags must be a list"),
    ({"function": "a", "flags": [1]}, "flags must be a list"),
])
def test_bad_function_assignments_are_refused(tmp_path, kwargs, why):
    net = fixture_net(tmp_path)
    before = net._project("sample")["config"]
    with pytest.raises(Exception, match=why):
        net.set_function_compiler("sample", **kwargs)
    assert net._project("sample")["config"] == before


def test_an_override_that_breaks_a_match_is_not_saved(tmp_path, monkeypatch):
    net = fixture_net(tmp_path)
    with net.store.tx() as db:
        db.execute("UPDATE functions SET status='matched', matched_source='void b(void) {}' WHERE name='b'")
    monkeypatch.setattr(net, "_compile", lambda *args: CompileResult(False, None, "invalid settings"))
    before = net._project("sample")["config"]
    with pytest.raises(NetworkError, match="break existing matches"):
        net.set_function_compiler("sample", "b", flags=["-O0"])
    assert net._project("sample")["config"] == before


def test_donated_job_carries_the_function_profile(tmp_path):
    from decompnet import jobs

    net = fixture_net(tmp_path)
    net.set_function_compiler("sample", "b", flags=["-O1", "-G0"])
    with net.store.tx() as db:
        db.execute("UPDATE functions SET status='asm' WHERE name='a'")
        db.execute("UPDATE functions SET best_score=1, best_source='void b(void) {}' WHERE name='b'")
    agent, _ = net.local_agent("function-test")
    assert jobs.next_job(net, agent)["flags"] == ["-O1", "-G0"]
