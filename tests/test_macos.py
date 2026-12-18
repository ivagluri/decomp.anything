"""Mac host selection and the Docker command boundary, without a Docker daemon."""

import plistlib
import subprocess
from pathlib import Path

import pytest

from decompnet import compiler, linuxbox, project, toolchains
from decompnet.app import launcher
from decompnet.rom import gba_candidates


@pytest.fixture
def mac(tmp_path, monkeypatch):
    monkeypatch.setattr(toolchains, "current_platform", lambda: "macos-arm64")
    monkeypatch.setattr(toolchains.wsl, "wanted", lambda: False)
    monkeypatch.setenv("DECOMPNET_TOOLCHAINS", str(tmp_path / "Application Support" / "toolchains"))
    return tmp_path


def test_mac_compilers(mac):
    assert toolchains.unsupported_cpu() is None
    for tid in ("gcc-2.7.2-kmc", "gcc-2.7.2-psx", "gcc-2.8.1-psx", "agbcc", "arm-gnu"):
        tc = toolchains.get(tid)
        assert tc.supported and not tc.via_container and not tc.via_wsl
        assert all(p["sha256"] for p in tc.parts_for())
        if tid.startswith("gcc"):
            assert len(tc.parts_for()) == len(tc.parts_for("macos-x86_64")) == len(tc.parts_for("linux-x86_64")) == 2
            assert not any("ianderse" in p["url"] for p in tc.parts_for("macos-x86_64"))
    assert not toolchains.get("adb").supported
    assert {t["id"] for t in toolchains.status() if t["container"]} == {"runtime-i386", "ee-gcc-2.96"}


def test_missing_docker_is_local_to_ps2(mac, monkeypatch):
    monkeypatch.setattr(linuxbox.shutil, "which", lambda _: None)
    with pytest.raises(toolchains.ToolchainError, match="Docker Desktop"):
        toolchains.install("ee-gcc-2.96")
    assert not toolchains.root().exists()


def test_ps2_uses_disposable_container(mac, monkeypatch):
    for tid in ("ee-gcc-2.96", "runtime-i386"):
        folder = toolchains.root() / "linux" / tid
        folder.mkdir(parents=True)
        (folder / toolchains.MANIFEST).write_text("{}")
    cfg = project.compiler_config(mac, {"compiler": {"toolchain": "ee-gcc-2.96"}})
    assert not cfg.wsl and cfg.runtime32 is None
    work = mac / "export"
    work.mkdir()

    def docker(cmd, **kwargs):
        assert cmd[:3] == ["docker", "run", "--rm"]
        assert cmd[cmd.index("--network") + 1] == "none"
        assert "--pull=never" in cmd and "--read-only" in cmd
        for tid in ("ee-gcc-2.96", "runtime-i386"):
            path = toolchains.path(tid)
            assert f"{path.resolve()}:{path}:ro" in cmd
        assert f"{work.resolve()}:/work:rw" in cmd
        assert "/work/main.c" in kwargs["input"] and "/work/main.o" in kwargs["input"]
        assert "ee-gcc" in kwargs["input"]
        return subprocess.CompletedProcess(cmd, 124, "", "")

    monkeypatch.setattr(linuxbox.subprocess, "run", docker)
    with pytest.raises(subprocess.TimeoutExpired):
        compiler.run_in(cfg, work, [*cfg.cmd[:2], "main.c", "-o", "main.o"], inputs=["main.c"], outputs=["main.o"])


def test_mac_shortcut_uses_the_checkout(mac, monkeypatch):
    monkeypatch.setattr(launcher.sys, "platform", "darwin")
    monkeypatch.setattr(Path, "home", lambda: mac)
    monkeypatch.setattr(launcher, "_decomp_exe", lambda: "/My Mac's checkout/decomp")
    launcher.install_launcher()
    contents = mac / "Applications/decomp.anything.app/Contents"
    plist = plistlib.loads((contents / "Info.plist").read_bytes())
    script = contents / "MacOS" / plist["CFBundleExecutable"]
    assert plist["CFBundleName"] == "decomp.anything"
    assert script.is_file() and "checkout/decomp" in script.read_text()


def test_thumb_call_survives_a_false_literal_mark():
    rom = bytes.fromhex("00 b5 00 f0 00 f8 00 bd")
    [(start, end, body)] = gba_candidates.bodies(rom, [gba_candidates.BASE], literals={2})
    assert (start, end) == (0, len(rom))
    assert [i.mnemonic for i in body] == ["push", "bl", "pop"]


def test_native_compiler_workspace_isolation(tmp_path):
    import sys

    if sys.platform != "darwin":
        return
    work = tmp_path / "compile"
    work.mkdir()
    tools = tmp_path / "toolchain"
    tools.mkdir()
    (tools / "input").write_text("readable")
    cfg = compiler.CompilerConfig(cmd=["sh"], ro_paths=(str(tools),))
    read = compiler.run_in(cfg, work, ["/bin/sh", "-c", "cat ../toolchain/input > result"])
    assert read.returncode == 0 and (work / "result").read_text() == "readable"
    denied = compiler.run_in(cfg, work, ["/bin/sh", "-c", "echo forbidden > ../toolchain/output"])
    assert denied.returncode != 0 and not (tools / "output").exists()
    denied = compiler.run_in(cfg, work, ["/bin/sh", "-c", "echo forbidden > ../outside"])
    assert denied.returncode != 0 and not (tmp_path / "outside").exists()
