"""Game Boy Advance from scratch: a homemade ROM built like GBA games (agbcc, pret-style), split by luvdis plus
decomp.wtf's pass for code nothing calls, and judged byte for byte by the ARM/Thumb matcher.

Demo Quest GBA (projects/demo-gba) is stripped of symbols in the ROM, so the test does what an agent does: split
off a function the finder merged, add one it didn't find, name things, write the C. Every function must match.
"""

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from elftools.elf.elffile import ELFFile

from decompnet import toolchains
from decompnet.app.engine import RomNetwork
from decompnet.forks import csource

ROOT = Path(__file__).resolve().parent.parent
DEMO = ROOT / "projects" / "demo-gba"
ROM, ELF = DEMO / "build" / "demoquest.gba", DEMO / "build" / "demoq_gba.elf"
GAME = ROOT / "projects" / "demo-n64" / "original"
FUNCTIONS = ["abs_s32", "player_take_damage", "count_alive_entities", "entity_update_physics", "entity_default_hp",
             "entity_spawn", "add_score", "checksum_save", "entity_collides", "game_tick", "clamp_s32", "lerp", "rng_next"]

pytestmark = pytest.mark.skipif(any(toolchains.installed(t) is None for t in ("agbcc", "arm-gnu", "luvdis")),
                                reason="needs agbcc, the Arm GNU toolchain and luvdis")


@pytest.fixture(scope="module")
def gba(tmp_path_factory):
    if not ROM.exists():
        subprocess.run([sys.executable, str(DEMO / "build.py")], check=True)
    work = tmp_path_factory.mktemp("gba")
    net = RomNetwork(work / "app.db", work)
    return net, net.import_rom(ROM, confirmed=True, log=lambda *_: None)


def test_import_finds_the_functions(gba):
    net, slug = gba
    ov = net.overview(slug)
    assert ov["platform"] == "gba" and ov["compiler"]["toolchain"] == "agbcc"
    with open(ELF, "rb") as fh:
        real = {s["st_value"] & ~1 for s in ELFFile(fh).get_section_by_name(".symtab").iter_symbols()
                if s["st_info"]["type"] == "STT_FUNC"}
    found = {r["vram"] for r in net.store.all("SELECT vram FROM functions")}
    assert len(found & real) >= 110 and not found - real  # most functions, and no false starts


def test_every_game_function_matches(gba):
    net, slug = gba
    agent, _ = net.local_agent("gba-agent")
    with open(ELF, "rb") as fh:
        syms = {s.name: s["st_value"] & ~1 for s in ELFFile(fh).get_section_by_name(".symtab").iter_symbols()
                if s.name}
    header = "\n".join(ln for ln in (GAME / "game.h").read_text().splitlines()
                       if not ln.startswith("#include") and not re.match(r"typedef \w+( \w+)? [su]\d+;|typedef \w+ f\d+;", ln))
    assert net.edit_context(agent, slug, "", header, "the game's types").startswith("✅")
    pid = net.project_row(slug)["id"]
    for name in FUNCTIONS:  # merged into the function before, or never found: split it off / add it
        row = net.store.one("SELECT name, vram FROM functions WHERE project_id=? AND vram<=? ORDER BY vram DESC LIMIT 1",
                            pid, syms[name])
        if row["vram"] != syms[name]:
            assert net.split_function(agent, slug, row["name"], f"0x{syms[name]:08X}", name).startswith("✅")
    table = net.symbols(pid)
    for name in [*FUNCTIONS, "g_player", "g_entities", "g_score", "g_frame_count", "g_rng_state",
                 "__mulsf3", "__addsf3", "__subsf3", "__divsi3", "__modsi3", "__floatsisf", "__fixsfsi",
                 "__ltsf2", "__gtsf2"]:
        if name in syms:
            current, offset = table.name_at(syms[name])
            if offset:
                current = f"D_{syms[name]:08X}"
            if current != name:
                net.rename_symbol(agent, slug, current, name)
                table = net.symbols(pid)
    source = (GAME / "game.c").read_text()
    scores = {name: net.attempt(agent, name, csource.get(source, name), slug)["score"] for name in FUNCTIONS}
    assert all(score == 0 for score in scores.values()), scores


def test_drafts_and_look_alikes(gba):
    net, slug = gba
    row = net.store.one("SELECT name FROM functions WHERE status='open' AND n_insns > 20 LIMIT 1")
    brief = net.get_function(row["name"], slug)
    assert "thumb_func_start" in brief or "push" in brief
    assert net.find_similar(slug, row["name"]).startswith(("Functions that look like", "No look-alikes"))


def test_export_rebuilds_the_rom(gba):
    """The exported tree (luvdis assembly + the matched C) rebuilds the ROM byte for byte, also from a fresh clone."""
    net, slug = gba
    out = net.export_rom(slug, log=lambda *_: None)
    assert out["identical"], out["log"]
    assert out["matched"] == len(FUNCTIONS) and not out["fallback"]
    root = Path(out["path"])
    assert "g_player" in (root / "src" / "player_take_damage.c").read_text()
    linked = (root / "build" / "game.ld").read_text()  # a matched function links its C, not its assembly
    assert "build/src/game_tick.o(.text)" in linked and "build/asm/game_tick.o" not in linked
    assert (root / "asm" / "game_tick.s").exists()  # the assembly stays as the reference
    # a fresh copy: what git keeps (no build/, asm/ or ROM), plus your ROM
    fresh = root.parent / "fresh"
    shutil.copytree(root, fresh, ignore=shutil.ignore_patterns("build", "asm", "baserom*"))
    shutil.copyfile(root / "baserom.gba", fresh / "baserom.gba")
    res = subprocess.run([sys.executable, "build.py"], cwd=fresh, capture_output=True, text=True, timeout=900)
    assert res.returncode == 0 and "identical" in res.stdout, res.stdout + res.stderr
    assert "13 of" in subprocess.run([sys.executable, "build.py", "status"], cwd=fresh, capture_output=True,
                                     text=True).stdout
    assert subprocess.run([sys.executable, "build.py", "check", "lerp"], cwd=fresh, capture_output=True,
                          text=True).returncode == 0


def _host_rom() -> bytearray:
    """A GBA image to append a crafted function to: the demo ROM when it is built, else a synthetic one (a branch
    over the header, the header's 192 bytes and a `bx lr`), so these luvdis checks need no demo build."""
    if ROM.exists():
        return bytearray(ROM.read_bytes())
    rom = bytearray(0x100)
    rom[0:4] = (0xEA00002E).to_bytes(4, "little")  # b 0xC0: the entry point every cartridge has
    rom[0xC0:0xC2] = bytes.fromhex("7047")  # bx lr
    return rom


def test_luvdis_survives_code_that_pops_more_than_it_pushed(tmp_path):
    """luvdis's stack model indexed outside its list after pops past the start (Spyro: Attack of the Rhynocs ended
    with "IndexError: list assignment index out of range"): such code is disassembled now."""
    from decompnet.rom import gba

    rom = _host_rom()
    at = gba.BASE + len(rom)
    rom += bytes.fromhex("ffbc ffbc ffbc 00b5 00bd 0000")  # pop {r0-r7} x3; push {lr}; pop {pc}
    (tmp_path / "rom.gba").write_bytes(rom)
    (tmp_path / "in.cfg").write_text(f"thumb_func 0x{at:X}\n")
    asm, found = gba._luvdis(tmp_path / "rom.gba", tmp_path, tmp_path / "in.cfg")
    assert at in found and "func_start" in asm


def test_luvdis_survives_a_partial_bl(tmp_path):
    """luvdis's exit analysis read a register operand every instruction writing pc has, so a partial `bl`
    (GBATEK THUMB.19: PC = LR + imm<<1, which luvdis decodes as a Thumb20 with no `rd`) ended Shaman
    King: Master of Spirits with "AttributeError: 'Thumb20' object has no attribute 'rd'" — 644 functions
    were already found; the crash came in the second pass, over code nothing calls."""
    from decompnet.rom import gba

    rom = _host_rom()
    at = gba.BASE + len(rom)
    rom += bytes.fromhex("a0f8")  # pbl: PC = LR + imm<<1, decoded as a Thumb20 (no `rd`)
    (tmp_path / "rom.gba").write_bytes(rom)
    (tmp_path / "in.cfg").write_text(f"thumb_func 0x{at:X}\n")
    asm, found = gba._luvdis(tmp_path / "rom.gba", tmp_path, tmp_path / "in.cfg")
    assert at in found and "func_start" in asm


def test_the_luvdis_fixes_still_apply(tmp_path):
    """luvdis_run.py patches luvdis by replacing exact source. If the pinned luvdis ever moves that code the
    fix would silently stop being applied while everything kept working, so it has to fail loudly instead —
    this checks both halves: the real source matches, and a source that doesn't is refused."""
    from decompnet.rom import luvdis_run

    if toolchains.installed("luvdis") is None:
        pytest.skip("needs luvdis")
    python = toolchains.venv_bin(toolchains.require("luvdis") / "venv", "python")
    where = subprocess.run([str(python), "-c", "import luvdis.analyze as m; print(m.__file__)"],
                           capture_output=True, text=True, check=True).stdout.strip()
    luvdis_run.patched(Path(where).read_text(encoding="utf-8"), where)  # must not raise
    with pytest.raises(SystemExit):
        luvdis_run.patched("# nothing this file patches\n", "/nonexistent")


def test_a_helper_linked_twice_gets_two_names(tmp_path, monkeypatch):
    """Two copies of libgcc's _call_via_r3 (Spyro Orange) broke the import on the functions' unique names."""
    from decompnet.rom import gba

    thunk = bytes.fromhex("1847c046")  # bx r3; nop
    fns = [gba.GbaFunction(f"sub_{a:08X}", a, a - gba.BASE, thunk, f"\tthumb_func_start sub_{a:08X}\n", 2, True, [],
                           gba.call_via(thunk)) for a in (0x08000200, 0x08000300)]
    monkeypatch.setattr(gba, "split", lambda *a, **k: fns)
    net = RomNetwork(tmp_path / "app.db", tmp_path)
    slug = net.import_rom(ROM, confirmed=True, log=lambda *_: None)
    names = [r["name"] for r in net.store.all("SELECT name FROM functions WHERE project_id=? ORDER BY vram",
                                              net.project_row(slug)["id"])]
    assert names == ["_call_via_r3", "_call_via_r3_08000300"]
