"""Banked cartridge projects: Game Boy and Game Boy Color (SM83), matched with SDCC from GBDK-2020.

Ported from the shared SynapticDreams/talentoscope 8-bit history (532ae41f: app/banked_import.py and the banked
parts of its app/engine.py), onto this app's mixins. The console lanes (rom/gb*.py) do the analysis; this module
keeps the project bookkeeping: import, the compile route through rom/gb_build, byte comparison, briefs, data
regions and splitting again without losing work. Master System and NES come later on the same tables.
"""

# pyright: reportAttributeAccessIssue=false
# A part of RomNetwork, read on its own: every self.<name> from another part (or Network) looks unknown to a type
# checker. RomNetwork is one class at runtime, and tests/test_engine_parts.py proves every name resolves there.

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from .. import toolchains
from ..network import NetworkError
from ..rom.symbols import AUTO_NAME

BANKED_PLATFORMS = ("gb", "gbc")
BANKED_ARCHS = ("sm83",)
BANKED_TOOLS = {"sm83": ("gbdk-2020", "rgbds", "mgbdis")}

GB_NOTES = (
    "### Game Boy (SDCC via GBDK-2020)",
    "- **Define the function with its own name** (e.g. `void func_000b58(void) { }`): the compiled "
    "object must contain the symbol the app is judging, or the compile is reported as an error.",
    "- Calling convention (`sdcccall(1)`): byte arguments arrive in A, E, B, D, C; the return value "
    "leaves in A. Write C and let the target assembly tell you which registers it used.",
    "- An `rst` call with a byte after it: `void func_000_0028(void) __z88dk_shortcall(0x28, 0);` then "
    "`func_000_0028();` builds to `rst $28` and the byte `0x00`.",
    "- Hardware registers and any absolute memory are **volatile pointers**: "
    "`*(volatile u8 *)0xFFF2 = v;` compiles to `ldh ($ff00+$f2), a`, `*(volatile u8 *)0x2100 = v;` "
    "compiles to `ld ($2100), a`, and `return *(volatile u8 *)0xC000;` reads a RAM byte.",
    "- To call another function, declare it and call it by name (`void func_004006(void);` … "
    "`func_004006();`): the ROM's own address is substituted, so the call is byte-exact.",
    "- SDCC turns a call in tail position into `jp`; if the target does `call … ; ret`, give the "
    "call something to do afterwards (a following statement, or return a value).",
    "- There is no m2c draft for SM83: the target assembly is the specification.",
    "- **Matches must come from C**: inline assembly (`__asm`), `__naked`, pragmas and `#include <…>` "
    "are rejected by the source policy, exactly as on every other platform.",
)


def with_edges(meta: str | None, edges: dict | None) -> str | None:
    """A function's meta with where its calls into the switchable bank go (offset -> ROM offset)."""
    m = json.loads(meta or "{}")
    if edges:
        m["edges"] = {str(k): v for k, v in sorted(edges.items())}
    else:
        m.pop("edges", None)
    return json.dumps(m) if m else None


def segments(info: dict) -> list[dict]:
    """One segment per 16 KiB bank, at the CPU address it runs at: bank 0 at 0x0000, the others in the window."""
    from ..rom import gb

    return [{"name": f"bank{b:03d}", "rom_start": b * gb.BANK_SIZE, "rom_end": min((b + 1) * gb.BANK_SIZE, info["size"]),
             "vram": 0 if b == 0 else 0x4000}
            for b in range(max(1, -(-info["size"] // gb.BANK_SIZE)))]


def _listed(asm: str) -> int:
    """How many instructions a listing shows (labels, comments and blank lines aside)."""
    return sum(1 for line in asm.splitlines()
               if line.strip() and not line.strip().startswith(";") and not re.match(r"^\s*[\w.$]+::?\s*$", line))


def _insert_function(db, pid: int, f, name: str, status: str) -> int:
    # vram is the CPU address the ROM's instructions use; rom_offset the flat file offset; the unit is the bank
    fid = db.execute(
        "INSERT INTO functions(project_id,name,size,n_insns,target,relocs,asm,seed,unit,vram,rom_offset,status,meta) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (pid, name, f.size, f.n_insns, f.code, json.dumps([list(r) for r in f.refs or []]), f.asm, None,
         f"bank{f.bank:03d}", f.vram, f.rom, status, with_edges(None, getattr(f, "edges", None)))).lastrowid
    db.execute("INSERT OR REPLACE INTO symbols(project_id,name,address,size,kind,preview) VALUES(?,?,?,?,?,?)",
               (pid, name, f.vram, f.size, "func", None))
    return fid


class BankedMixin:
    auto_install_tools = True  # tests and room members turn this off: an import never needs the network to work

    def is_banked(self, proj) -> bool:
        return (proj["arch"] or "").lower() in BANKED_ARCHS and self.cfg(proj).get("kind") == "rom"

    def _ensure_tools(self, ids, log) -> None:
        """Install whichever of these toolchains is missing; a failure is said and the import goes on without it."""
        if not self.auto_install_tools:
            return
        for tid in ids:
            try:
                tc = toolchains.get(tid)
            except toolchains.ToolchainError:
                continue
            if toolchains.installed(tid) is not None or not tc.parts_for():
                continue
            log(f"installing {tc.name} (needed for this game)")
            try:
                toolchains.install(tid, log=lambda line: log(f"  {line}"))
            except Exception as e:  # noqa: BLE001 offline, a bad download...: the import still works, with less
                log(f"couldn't install {tc.name}: {e}")

    @staticmethod
    def _store_regions(db, project_id: int, regions: list) -> None:
        """The stretches of a banked project's ROM its split found aren't code: (flat, size, kind, why) each."""
        db.execute("DELETE FROM data_regions WHERE project_id=?", (project_id,))
        db.executemany("INSERT OR REPLACE INTO data_regions(project_id,rom_offset,size,kind,why) VALUES(?,?,?,?,?)",
                       [(project_id, int(r[0]), int(r[1]), str(r[2]), str(r[3])) for r in regions])

    # ------------------------------------------------------------------ import

    def _import_banked(self, picked, slug: str, workdir: Path, log, context_header: str) -> str:
        """Game Boy / Game Boy Color: functions found by mgbdis (checked by rebuilding the ROM with RGBDS) or the
        built-in call-graph split. Matching is live when GBDK-2020 is installed; without it the project stays
        readable (functions shown as assembly), rather than handing out work nobody can judge."""
        from ..rom import gb, gb_build

        info, arch = picked.info, "sm83"
        self._ensure_tools(BANKED_TOOLS[arch], log)
        report: dict = {}
        fns = gb.split(workdir / picked.filename, workdir, log=log, report=report)
        matchable = gb_build.available(arch)
        # named even when not installed: the overview reads it (and says it is missing)
        compiler = {"toolchain": gb_build.TOOLCHAIN, "flags": ["--fsigned-char"], "timeout": 120,
                    "provenance": "explicit" if matchable else "unavailable",
                    "note": ("SDCC/GBDK-2020 through decompnet.rom.gb_build (absolute symbol mode)" if matchable else
                             "the Game Boy C toolchain (GBDK-2020) is not installed: install it from Setup, or import "
                             "the game again")}
        cfg = {
            "kind": "rom", "platform": info["platform"], "big_endian": False, "gp": 0, "arch": arch,
            "splitter": report.get("splitter", "built-in"),  # "built-in" is approximate for the Game Boy
            "rom": {**info, "file": picked.filename, "program": picked.filename},
            "segments": segments(info),
            "compiler": compiler,
            "legal": {"basis": "personal-copy", "license": "personal use only",
                      "statement": "imported by the owner of this copy of the game, who confirmed it was legally obtained",
                      "confirmed_at": time.time()},
            "context": {"file": None},
        }
        approx = " · approximate split (mgbdis and rgbds not installed)" if cfg["splitter"] == "built-in" else ""
        lane = "matched with SDCC/GBDK-2020" if matchable else "reading lane only (no C toolchain yet)"
        with self.store.tx() as db:
            pid = db.execute("INSERT INTO projects(slug,name,description,arch,big_endian,root,config) VALUES(?,?,?,?,?,?,?)",
                             (slug, info["title"],
                              f"{info['cartridge']} · {info['cgb']['mode']} · {len(fns)} functions · {lane}{approx}",
                              arch, 0, str(workdir), json.dumps(cfg))).lastrowid
            names: set[str] = set()
            for f in fns:
                name = f.name if f.name not in names else f"{f.name}_{f.rom:06x}"  # banks share CPU addresses
                names.add(name)
                _insert_function(db, pid, f, name, "open" if matchable else "asm")
            db.execute("INSERT INTO context_versions(project_id,version,header,agent_id,message,created_at,unit) "
                       "VALUES(?,?,?,?,?,?,?)", (pid, 1, context_header, None, "basic types", time.time(), ""))
            self._store_regions(db, pid, report.get("regions") or [])
            self._event(db, pid, None, "import", f"{len(fns)} functions from {info['title']}")
        if matchable:
            log(f"ready: {len(fns)} functions to decompile with SDCC/GBDK-2020 ({gb_build.TOOLCHAIN})")
        else:
            log(f"ready: {len(fns)} functions disassembled. The C toolchain (GBDK-2020) is not installed, "
                "so they are shown as assembly until it is")
        return slug

    # ------------------------------------------------------------------ matching

    def _compile(self, proj, header: str, source: str):
        """SM83 candidates go through gb_build (SDCC and its assembler) instead of the ELF pipeline, with the
        project's own symbol addresses injected, so `_banked_evaluate` compares bytes directly. The payload carries
        every function the source defines; the judged one is picked by name."""
        if not self.is_banked(proj):
            return super()._compile(proj, header, source)  # type: ignore[misc]
        from ..compiler import CompileResult
        from ..rom import gb_build

        cfg = self.cfg(proj)
        symbols = {n: sym.address for n, sym in self.symbols(proj["id"]).by_name.items()}
        compiler = cfg.get("compiler") or {}
        inc = tuple(str((Path(proj["root"]) / p).resolve()) for p in compiler.get("include_dirs", []))
        flags = compiler.get("flags")
        notes: list[str] = []
        extra: dict[str, Any] = {} if flags is None else {"opt": list(flags)}  # the project's own, as set in Setup
        try:
            payload = gb_build.build_payload(source, context_header=header, symbols=symbols, include_dirs=inc,
                                             arch=proj["arch"], notes=notes, **extra)
        except Exception as e:  # noqa: BLE001 a build failure is a compile failure, reported like any other
            return CompileResult(False, None, f"{type(e).__name__}: {e}")
        return CompileResult(True, payload, "\n".join(notes))

    def _banked_evaluate(self, fn, obj: bytes):
        from ..elfobj import function_from_payload

        cand = function_from_payload(obj, fn["name"])
        if cand is None:
            return None, None, [f"the candidate didn't define {fn['name']}"]
        exact = cand.code == bytes(fn["target"] or b"")
        return cand, exact, ([] if exact else ["the compiled bytes differ from the ROM's"])

    def _banked_target_obj(self, fn, proj):
        from ..elfobj import FunctionObj

        return FunctionObj(fn["name"], proj["arch"], False, bytes(fn["target"] or b""), [])

    def _banked_asm_text(self, fn, proj) -> str:
        from ..rom import gb_hw

        text = fn["asm"] or ""
        if fn["target"] and _listed(text) != (fn["n_insns"] or 0):
            text = self._sm83_listing(proj, fn)
        mbc = self.cfg(proj)["rom"].get("mbc") or ""
        return gb_hw.name_listing(text, gb_hw.mapper_of(mbc))  # registers by name (hardware.inc 6.0)

    def _sm83_listing(self, proj, fn) -> str:
        """A Game Boy function's whole listing, from its bytes, when the split's text isn't the function's: mgbdis's
        text for a label stops at the next label (or runs on into the data after it), and an internal branch target
        has a few of its instructions or none. In RGBDS's brackets, with the names of the functions it reaches."""
        from ..rom import sm83

        bank = (fn["rom_offset"] or 0) // 0x4000
        lines = sm83.asm_text(bytes(fn["target"]), fn["vram"] or 0, width=4).splitlines()
        targets = sorted({int(t, 16) for line in lines for t in re.findall(r"\b(?:call|jp|jr)\b[^$]*\$([0-9a-f]{4})\b", line)})
        names = {}
        for at in range(0, len(targets), 500):
            chunk = targets[at:at + 500]
            for r in self.store.all(f"SELECT name, vram, rom_offset FROM functions WHERE project_id=? AND vram IN "
                                    f"({','.join('?' * len(chunk))})", proj["id"], *chunk):
                if (r["rom_offset"] or 0) // 0x4000 == (0 if r["vram"] < 0x4000 else bank):  # bank 0, or this bank
                    names[r["vram"]] = r["name"]

        def tidy(line: str) -> str:
            line = re.sub(r"\(\$ff00\+\$([0-9a-f]{2})\)", r"[$ff\1]", line)
            line = re.sub(r"\(([^()]*)\)", r"[\1]", line)
            return re.sub(r"\b(call|jp|jr)((?: n?[zc],)?) \$([0-9a-f]{4})\b",
                          lambda m: f"{m.group(1)}{m.group(2)} {names.get(int(m.group(3), 16), '$' + m.group(3))}", line)
        return "; the whole function, from its bytes\n" + "\n".join(tidy(line) for line in lines)

    def _banked_brief(self, fn, proj) -> list[str]:
        return ["", *GB_NOTES]

    # ------------------------------------------------------------------ split again

    def resplit_banked(self, slug: str, apply: bool = False, log=print) -> dict:
        """Split a Game Boy game again with this version's splitter, keeping the work done on it: a function whose
        start, address and bytes don't change keeps its row (name, status, attempts, notes); a matched function is
        never removed (new functions that would overlap it are left out); notes on a function that goes move to the
        new function that covers its start (else to the project). Without `apply`, only says what would change."""
        from ..rom import gb

        proj = self._project(slug)
        cfg = self.cfg(proj)
        if not self.is_banked(proj):
            raise NetworkError("splitting again is for Game Boy projects")
        if slug in self.links:
            raise NetworkError("a room member's copy follows its host's split: the host splits again")
        root = Path(proj["root"])
        rom_path = root / cfg["rom"]["file"]
        if not rom_path.is_file():
            raise NetworkError(f"the project's copy of the game ({cfg['rom']['file']}) isn't in its folder any more")
        report: dict = {}
        fns = gb.split(rom_path, root, log=log, report=report)
        old = self.store.all("SELECT * FROM functions WHERE project_id=?", proj["id"])
        by_off = {r["rom_offset"]: r for r in old if r["rom_offset"] is not None}
        kept, fresh = set(), []
        for f in fns:
            r = by_off.get(f.rom)
            if r is not None and r["vram"] == f.vram and bytes(r["target"] or b"") == f.code:
                kept.add(r["id"])
            else:
                fresh.append(f)
        held = [(r["rom_offset"], r["rom_offset"] + (r["size"] or 0)) for r in old
                if r["status"] == "matched" and r["id"] not in kept and r["rom_offset"] is not None]
        fresh = [f for f in fresh if not any(lo < f.rom + len(f.code) and f.rom < hi for lo, hi in held)]
        gone = [r for r in old if r["id"] not in kept and r["status"] != "matched"]
        noted = {r["id"] for r in gone if self.store.one("SELECT 1 FROM notes WHERE function_id=?", r["id"])}
        regions = [r for r in report.get("regions") or []
                   if not any(lo < r[0] + r[1] and r[0] < hi for lo, hi in held)]  # a matched function keeps its bytes
        out = {"before": len(old), "after": len(kept) + len(held) + len(fresh), "kept": len(kept),
               "matched_kept": len([r for r in old if r["status"] == "matched"]), "added": len(fresh),
               "removed": len(gone), "notes_moved": len(noted),
               "data_before": self.store.one("SELECT COALESCE(SUM(size), 0) AS n FROM data_regions WHERE project_id=?",
                                             proj["id"])["n"],
               "data_after": sum(r[1] for r in regions),
               "bytes_before": sum(r["size"] or 0 for r in old),
               "bytes_after": sum((r["size"] or 0) for r in old if r["id"] in kept or r["status"] == "matched")
               + sum(f.size for f in fresh)}
        if not apply:
            return out
        spans = [(f.rom, f.rom + len(f.code), f) for f in fresh] + [
            (r["rom_offset"], r["rom_offset"] + (r["size"] or 0), r) for r in old if r["id"] in kept or r["status"] == "matched"]
        names = {r["name"] for r in old if r["id"] in kept or r["status"] == "matched"}
        renamed = {r["rom_offset"]: r["name"] for r in gone if not AUTO_NAME.match(r["name"])}
        # matched C calls functions by name: one that goes keeps its name as a symbol (its address is still the
        # routine's), or those matches would stop compiling
        used = "\n".join(r["matched_source"] or "" for r in old if r["status"] == "matched")
        with self.store.tx() as db:
            for r in gone:
                db.execute("DELETE FROM claims WHERE function_id=?", (r["id"],))
                db.execute("DELETE FROM twin_misses WHERE function_id=?", (r["id"],))
                db.execute("DELETE FROM functions WHERE id=?", (r["id"],))
                if not re.search(rf"\b{re.escape(r['name'])}\b", used):
                    db.execute("DELETE FROM symbols WHERE project_id=? AND name=?", (proj["id"], r["name"]))
            new_ids = {}
            for f in fresh:
                name = renamed.get(f.rom, f.name)  # a name someone gave the function that started here stays
                if name in names:
                    name = f"{f.name}_{f.rom:06x}" if f.name in names else f.name
                names.add(name)
                new_ids[f.rom] = _insert_function(db, proj["id"], f, name, "open")
            for f in fns:  # a function that stays: its calls into the window and its listing, as this split read them
                r = by_off.get(f.rom)
                if r is None or r["id"] not in kept:
                    continue
                if getattr(f, "edges", None) or "edges" in (r["meta"] or ""):
                    db.execute("UPDATE functions SET meta=? WHERE id=?", (with_edges(r["meta"], f.edges), r["id"]))
                if f.asm and f.asm != r["asm"]:
                    db.execute("UPDATE functions SET asm=?, n_insns=?, relocs=? WHERE id=?",
                               (f.asm, f.n_insns, json.dumps([list(x) for x in f.refs or []]), r["id"]))
            for r in gone:  # its notes go to whatever covers its start now
                if r["id"] not in noted:
                    continue
                owner = next((x for lo, hi, x in spans if lo <= (r["rom_offset"] or -1) < hi), None)
                fid = (new_ids.get(owner.rom) if hasattr(owner, "rom") else owner["id"]) if owner is not None else None
                db.execute("UPDATE notes SET function_id=? WHERE function_id=?", (fid, r["id"]))
            self._store_regions(db, proj["id"], regions)
            cfg["segments"] = segments(cfg["rom"])
            cfg["splitter"] = report.get("splitter", cfg.get("splitter"))
            db.execute("UPDATE projects SET config=? WHERE id=?", (json.dumps(cfg), proj["id"]))
            self._event(db, proj["id"], None, "split", f"split again: {out['kept']} functions unchanged, {out['added']} "
                        f"new, {out['removed']} gone ({out['matched_kept']} matched kept)")
        for cache in (self._xrefs, self._ops, self._syms, self._roms):
            cache.pop(proj["id"], None)
        with self.twins._lock:
            self.twins._prints.pop(proj["id"], None)
        self.twins.set_aside_asm(self._project(slug))  # the new functions, through the set-aside rules
        log(f"split again: {out['after']} functions ({out['kept']} unchanged, {out['added']} new, {out['removed']} gone)")
        return out
