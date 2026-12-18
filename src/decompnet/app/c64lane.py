"""The Commodore 64 lane: a program's RAM image split into routines, all of them on the assembly track.

Ported from the talentoscope fork (529be387: the C64 parts of its app/engine.py), onto this app's mixins. The rom
modules (rom/c64*.py) read the container, run the program to unpack it, find the routines and judge their documented
py65 assembly; this module is the project bookkeeping around them: the import, $-addresses for functions, symbols and
read_data, creating and deleting routines, cutting and joining them by their bytes, the order routines are handed out
in (callees before callers), and what a brief says about one. There is no C match on this lane: every routine is
documented in assembly (app/asmtrack.py).
"""

# pyright: reportAttributeAccessIssue=false
# A part of RomNetwork, read on its own: every self.<name> from another part (or Network) looks unknown to a type
# checker. RomNetwork is one class at runtime, and tests/test_engine_parts.py proves every name resolves there.

from __future__ import annotations

import json
import re
import time
from pathlib import Path

from ..network import Agent, NetworkError
from ..rom.symbols import IDENT
from .asmtrack import GIVEN_UP, set_aside_reason
from .platform import BASE_HEADER

_C64_ADDR = re.compile(r"^(?:\$|0x)([0-9A-Fa-f]{1,4})$")  # $8929 / 0x8929 on the C64


def _c64_under_rom(cpu: int) -> str:
    """Which C64 ROM normally sits at ``cpu`` (BASIC at $A000-$BFFF, KERNAL at $E000-$FFFF); empty elsewhere."""
    return "BASIC" if 0xA000 <= cpu <= 0xBFFF else "KERNAL" if 0xE000 <= cpu <= 0xFFFF else ""


class C64Mixin:
    CREATE_LONGEST = 512  # bytes create_function follows from its start looking for the routine's end

    # ------------------------------------------------------------------ import

    def _import_c64(self, picked, slug: str, workdir: Path, log) -> str:
        """A Commodore 64 program: the C64R snapshot's functions, labelled, on the assembly track.

        There is no C match. Each routine is hand-written 6510 and documented with py65. The context
        header carries the hardware map and the BASIC/KERNAL names."""
        from ..rom import c64, c64_hw

        info = picked.info
        report: dict = {}
        fns = c64.split(workdir / picked.filename, workdir, log=log, report=report)
        header = BASE_HEADER.format(title=info["title"]) + "\n" + c64_hw.context_header()
        cfg = {
            "kind": "rom", "platform": "c64", "big_endian": False, "gp": 0, "arch": "6510",
            "splitter": "c64",
            "rom": {**info, "file": picked.filename, "program": picked.filename},
            "segments": [{"name": "ram", "rom_start": c64.HEADER, "rom_end": c64.HEADER + c64.RAM, "vram": 0}],
            "compiler": {"toolchain": "py65", "flags": [], "timeout": 60, "provenance": "explicit",
                         "note": "Commodore 64 routines are documented as 6510 assembly (py65), not matched from C"},
            "legal": {"basis": "personal-copy", "license": "personal use only",
                      "statement": "imported by the owner of this copy of the game, who confirmed it was legally obtained",
                      "confirmed_at": time.time()},
            "context": {"file": None},
            "built_with": None,
            "coverage": report.get("coverage") or {},
        }
        found = report.get("found") or {}

        def meta_of(f) -> str:
            """Certain functions are reached from a real entry point; probable ones were scored from bytes no code
            reaches, and an agent can find they aren't code at all."""
            how = found.get(f.vram) or {"confidence": "certain"}
            extra = {"c64_found": how["confidence"], "c64_why": how.get("why") or ""}
            if how["confidence"] == "probable":
                extra["c64_score"] = how.get("score")
            return json.dumps({"asm_code": "hand-written 6510 machine code", **extra})
        how = info.get("method") or "static"
        probable = sum(1 for v in found.values() if v.get("confidence") == "probable")
        description = (f"Commodore 64 · entry ${info.get('entry', 0):04X} ({how}) · {len(fns)} functions"
                       + (f" ({probable} probable)" if probable else ""))
        now = time.time()
        with self.store.tx() as db:
            pid = db.execute(
                "INSERT INTO projects(slug,name,description,arch,big_endian,root,config) VALUES(?,?,?,?,?,?,?)",
                (slug, info["title"], description, "6510", 0, str(workdir), json.dumps(cfg))).lastrowid
            names: set[str] = set()
            for f in fns:
                name = f.name if f.name not in names else f"{f.name}_{f.rom:06x}"
                names.add(name)
                db.execute(
                    "INSERT INTO functions(project_id,name,size,n_insns,target,relocs,asm,seed,unit,vram,rom_offset,"
                    "status,meta) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (pid, name, f.size, f.n_insns, f.code, json.dumps([list(r) for r in f.refs or []]),
                     f.asm, None, "ram", f.vram, f.rom, "asm", meta_of(f)))
                db.execute("INSERT INTO symbols(project_id,name,address,size,kind,preview) VALUES(?,?,?,?,?,?)",
                           (pid, name, f.vram, f.size, "func", None))
            for name, addr, kind, desc in c64_hw.symbols():
                if name in names:
                    continue
                names.add(name)
                db.execute("INSERT INTO symbols(project_id,name,address,size,kind,preview) VALUES(?,?,?,?,?,?)",
                           (pid, name, addr, 0, kind, (desc or "")[:240]))
            db.execute("INSERT INTO context_versions(project_id,version,header,agent_id,message,created_at,unit) "
                       "VALUES(?,?,?,?,?,?,?)", (pid, 1, header, None, "C64 memory map", now, ""))
            self._store_regions(db, pid, report.get("regions") or [])
            self._event(db, pid, None, "import",
                        f"{len(fns)} functions from {info['title']}; entry ${info.get('entry', 0):04X} ({how})")
        log(f"ready: {len(fns)} functions at entry ${info.get('entry', 0):04X} ({info.get('note') or how}). "
            "Document them as 6510 assembly.")
        return slug

    # ------------------------------------------------------------------ addresses

    def _c64_addr(self, name: str | None, project: str | None):
        """(project, address) when `name` is a C64 address written as $8929 or 0x8929; otherwise None."""
        m = _C64_ADDR.match(name.strip()) if name else None
        if not m:
            return None
        try:
            proj = self._project(project)
        except NetworkError:
            return None
        if self.cfg(proj).get("platform") != "c64":
            return None
        return proj, int(m.group(1), 16)

    def _c64_function(self, name: str | None, project: str | None):
        """The routine a C64 address names (`$695A`), or None when `name` isn't one."""
        c64 = self._c64_addr(name, project)
        if c64 is None:
            return None
        proj, a = c64
        rows = self.store.all("SELECT * FROM functions WHERE project_id=? AND vram=?", proj["id"], a)
        if len(rows) == 1:
            return rows[0]
        if rows:
            raise NetworkError(f"${a:04X} starts a routine in several banks; use its name: "
                               + ", ".join(r["name"] for r in rows))
        inside = self.store.one("SELECT name, vram FROM functions WHERE project_id=? AND vram<? AND vram+size>? "
                                "ORDER BY vram DESC LIMIT 1", proj["id"], a, a)
        if inside is not None:
            raise NetworkError(f"${a:04X} is inside {inside['name']} (it starts at ${inside['vram']:04X}, this is "
                               f"{a - inside['vram']} bytes in), not the start of a routine: "
                               f"get_function(\"{inside['name']}\")")
        raise NetworkError(f"no routine starts at ${a:04X} and it is not inside one; "
                           f"read the bytes with read_data(\"${a:04X}\", 32)")

    def _c64_listing(self, text: str, proj) -> str:
        """A routine's listing with the chip registers named, and its own routines' names at their addresses."""
        from ..rom import c64_hw

        own = {r["vram"]: r["name"] for r in self.store.all(
            "SELECT name, vram FROM functions WHERE project_id=? AND vram IS NOT NULL", proj["id"])}
        return c64_hw.name_listing(text, own)

    def _c64_read_address(self, proj, syms, what: str):
        """C64 addresses as written to read_data: $0801, 0x0801, 0801 (None when `what` is a symbol or not one)."""
        if syms.by_name.get(what.strip()):
            return None
        m = re.fullmatch(r"(?:0x|\$)?0*([0-9A-Fa-f]{1,4})", what.strip())
        return int(m.group(1), 16) if m else None

    def _c64_read(self, proj, syms, addr: int, length: int) -> str:
        """read_data on the C64, but for the program's BASIC part (which agents never read)."""
        if held := self._c64_held(proj):
            lo, hi = held
            if lo <= addr < hi:
                return f"{syms.label(addr)} at ${addr:04X}: not part of the machine code; there is nothing here to read."
            if addr < lo < addr + length:
                length = lo - addr
        return self._read_c64(proj, syms, addr, length)


    _C64_WRITES = ("sta", "stx", "sty", "inc", "dec", "asl", "lsr", "rol", "ror")

    def _read_c64(self, proj, syms, addr: int, length: int) -> str:
        """read_data on the C64: the RAM as the program left it once loaded, by $-address, its 16-bit words low byte
        first, which routine holds the first byte (and whether it's an operand inside an instruction), and which
        routines read, write or index into the bytes shown, so an agent doesn't have to work any of that out."""
        from ..rom import mos6502
        from ..rom.c64 import _mem_operand

        data = self.reader(proj)(addr, length)
        label = syms.label(addr)
        head = f"${addr:04X}" if re.fullmatch(r"(?:D_|0x|\$)?[0-9A-Fa-f]+", label) else f"{label} at ${addr:04X}"
        if not data:
            return f"{head}: not in the program's memory as the project holds it."
        end = addr + len(data)
        out = [f"{head} (bytes as they were once the program had loaded; it may change them as it runs)"]
        flat = self._lane(proj, "6510").flat_of(addr, 0)
        for d in self.store.all("SELECT * FROM data_regions WHERE project_id=? AND rom_offset<? AND rom_offset+size>? "
                                "AND why LIKE 'not code%'", proj["id"], flat + len(data), flat):
            out.append(f"recorded as data from ${d['rom_offset'] - flat + addr:04X}, {d['size']} bytes: {d['why']}")
        for i in range(0, len(data), 16):
            chunk = data[i:i + 16]
            out.append(f"  {addr + i:04X}: {chunk.hex(' '):<47}  {''.join(chr(c) if 32 <= c < 127 else '.' for c in chunk)}")
        words = [int.from_bytes(data[i:i + 2], "little") for i in range(0, min(len(data), 32) - 1, 2)]
        if words:
            out.append(f"as 16-bit words from ${addr:04X} (low byte first): " + " ".join(f"${w:04X}" for w in words))
        rows = self.store.all("SELECT name, vram, size, target FROM functions WHERE project_id=? ORDER BY vram",
                              proj["id"])
        uses: list[tuple[int, str]] = []
        insns: list[tuple[int, str, str]] = []  # instructions that start in the bytes shown, as their routine decodes them
        where = ""
        for r in rows:
            code, base = bytes(r["target"] or b""), r["vram"]
            if not code or base is None:
                continue
            for a, text, n in mos6502.disassemble(code, base):
                if addr <= a < end:
                    insns.append((a, r["name"], text))
                if not where and a <= addr < a + n:
                    where = (f"${addr:04X} is the first byte of `{text}` in {r['name']}" if a == addr else
                             f"${addr:04X} is an operand byte of `{text}` at ${a:04X} in {r['name']} (code that "
                             "changes it changes that instruction)")
                mem = _mem_operand(text)
                if mem is None:
                    continue
                op = text.split(" ", 1)[0]
                verb = "written" if op in self._C64_WRITES else "read"
                if addr <= mem < end:
                    uses.append((mem, f"${mem:04X} {verb} by {r['name']} at ${a:04X} (`{text}`)"))
                elif re.search(r",\s*[xy]\s*$", text) and "(" not in text and mem < addr <= mem + 255:
                    uses.append((mem, f"{verb} through ${mem:04X} plus an index by {r['name']} at ${a:04X} "
                                      f"(`{text}`), which may reach here"))
        owner = next((r for r in rows if r["vram"] is not None and r["vram"] <= addr < r["vram"] + (r["size"] or 0)),
                     None)
        if where:
            out.append(where + ".")
        elif owner is not None:
            out.append(f"${addr:04X} is inside {owner['name']}, in bytes its instructions skip over (data).")
        else:
            out.append(f"${addr:04X} is between routines: no routine's code covers it, so it is most likely a "
                       "variable or a table.")
        shown = 40
        if insns:
            insns.sort()
            names = list(dict.fromkeys(n for _a, n, _t in insns))
            out.append(f"as code ({', '.join(names)}), decoded for you; don't decode the hex yourself:")
            out += [f"  {a:04X}  {t}" for a, _n, t in insns[:shown]]
            if len(insns) > shown:
                out.append(f"  ... {len(insns) - shown} more instructions: read_data(\"${insns[shown][0]:04X}\")")
        elif owner is None:
            guess = [(a, t) for a, t, _n in mos6502.disassemble(data, addr)][:16]
            if guess:
                out.append("no routine covers these bytes, so they are probably data; only if they are code, they "
                           "would decode as:")
                out += [f"  {a:04X}  {t}" for a, t in guess]
        if uses:
            uses.sort()
            out.append("used by the code: " + "; ".join(u for _m, u in uses[:16])
                       + (f"; and {len(uses) - 16} more" if len(uses) > 16 else "") + ".")
        else:
            out.append("no routine reads or writes these bytes by their address (a pointer may still reach them).")
        return "\n".join(out)

    def _c64_held(self, proj) -> tuple[int, int] | None:
        """A C64 program's BASIC part, which agents never read: the range from the load address to BASIC's end, unless
        the program was unpacked over its own BASIC stub (the entry is inside it, so those bytes are code now)."""
        rom = self.cfg(proj).get("rom") or {}
        lo, hi, entry = int(rom.get("load") or 0), int(rom.get("basic_end") or 0), int(rom.get("entry") or 0)
        if not 0 < lo < hi or lo <= entry < hi:
            return None
        return lo, hi

    # ------------------------------------------------------------------ agents add and remove routines

    @staticmethod
    def _agent_reason(reason: str, example: str) -> str:
        reason = " ".join(str(reason or "").split())
        if len(reason) < 20:
            raise NetworkError(f"say why in a sentence ({example})")
        return reason[:500]

    def _free_name(self, project_id: int, name: str) -> bool:
        return bool(IDENT.match(name)) and self.store.one(
            "SELECT 1 FROM functions WHERE project_id=? AND name=? UNION ALL SELECT 1 FROM symbols WHERE project_id=? "
            "AND name=?", project_id, name, project_id, name) is None

    def _layout_changed(self, project_id: int) -> None:
        for cache in (self._xrefs, self._ops, self._syms):
            cache.pop(project_id, None)
        with self.twins._lock:
            self.twins._prints.pop(project_id, None)

    @staticmethod
    def _c64_status(code: bytes, cpu: int, meta: dict) -> tuple[str, str]:
        """(status, meta JSON) for a C64 routine's (new) bytes: every routine is on the assembly track, so a cut or
        joined one is documented afresh."""
        meta = {k: v for k, v in meta.items() if k != "sample"}
        meta.setdefault("asm_code", "hand-written 6510 machine code")
        return "asm", json.dumps(meta)


    def _c64_only(self, project: str | None, what: str):
        """The C64 project an agent's create_function or delete_function is for: not in a room (its host decides)."""
        self._rom_only(project, what)
        if self._link(project) is not None:
            raise NetworkError(f"in a room, {what} is the host's: leave a note (add_note) saying what you found")
        proj = self._project(project)
        if self.cfg(proj).get("platform") != "c64":
            raise NetworkError(f"{what} is for C64 projects for now")
        return proj

    def create_function(self, agent: Agent, project: str | None, at: str, reason: str, new_name: str = "") -> str:
        """An agent adds a routine the function finder missed (reached only through a jump table, say). Its bytes run
        from `at` to its first rts, rti or jmp, or to the next routine; it goes on the assembly track like a cut-off
        part. C64 only for now."""
        proj = self._c64_only(project, "create_function")
        m = _C64_ADDR.match(str(at or "").strip())
        if not m:
            raise NetworkError("`at` must be the address where the routine starts, like $1A00")
        addr = int(m.group(1), 16)
        reason = self._agent_reason(reason, 'how it is reached, e.g. "jump table at $1F00, entry 3, jumps here"')
        held = self._c64_held(proj)
        if held is not None and held[0] <= addr < held[1]:
            raise NetworkError(f"${addr:04X} is in the program's BASIC, which isn't machine code")
        rows = self.store.all("SELECT * FROM functions WHERE project_id=?", proj["id"])
        for r in rows:
            lo = r["vram"]
            if lo is None:
                continue
            if lo == addr:
                raise NetworkError(f"{r['name']} already starts at ${addr:04X}")
            if lo < addr < lo + (r["size"] or 0):
                raise NetworkError(f"${addr:04X} is inside {r['name']} (it starts at ${lo:04X}, {r['size']} bytes): cut "
                                   f"it there with split_function(\"{r['name']}\", at=\"${addr:04X}\")")
        nxt = min((r["vram"] for r in rows if r["vram"] is not None and r["vram"] > addr), default=0x10000)
        limit = min(nxt, addr + self.CREATE_LONGEST, 0x10000)
        data = self.reader(proj)(addr, limit - addr) or b""
        if not data:
            raise NetworkError(f"${addr:04X} isn't in the program's memory as the project holds it")
        lane = self._lane(proj, "6510")
        size, end = 0, ""
        for a, text, n in lane.insns(data, addr):
            text = text.strip()
            if text.startswith(("db ", "brk")) or a + n > limit:
                if size == 0:
                    raise NetworkError(f"${addr:04X} doesn't decode as code (`{text}`): it's data, or the routine starts "
                                       "elsewhere. read_data shows the bytes")
                end = f"it stops before `{text}` at ${a:04X}, which isn't an instruction"
                break
            size += n
            if lane.flow(text)[0] in ("ret", "jump"):
                end = f"it ends with `{text}` at ${a:04X}"
                break
        else:
            if addr + size >= nxt:
                end = f"it runs on into the routine at ${nxt:04X}"
            else:
                raise NetworkError(f"no rts, rti or jmp within {self.CREATE_LONGEST} bytes of ${addr:04X}: it probably "
                                   "isn't the start of a routine")
        code = data[:size]
        flat = lane.flat_of(addr, 0)
        new_name = (new_name or lane.name(flat, addr)).strip()
        if not self._free_name(proj["id"], new_name):
            raise NetworkError(f"`{new_name}` is not a free name")
        status, meta = self._c64_status(code, addr, {"c64_found": "agent", "c64_why": f"created by {agent.name}: {reason}"})
        unit = rows[0]["unit"] if rows else "ram"
        with self.store.tx() as db:
            db.execute("DELETE FROM data_regions WHERE project_id=? AND rom_offset<? AND rom_offset+size>?",
                       (proj["id"], flat + size, flat))
            db.execute("INSERT INTO functions(project_id,name,size,n_insns,target,relocs,asm,seed,unit,vram,rom_offset,"
                       "status,meta) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (proj["id"], new_name, size, len(lane.insns(code, addr)), code,
                        json.dumps(lane.refs(code, addr, flat)), lane.listing(code, addr), None, unit, addr, flat,
                        status, meta))
            db.execute("INSERT OR REPLACE INTO symbols(project_id,name,address,size,kind) VALUES(?,?,?,?,?)",
                       (proj["id"], new_name, addr, size, "func"))
            self._event(db, proj["id"], agent.id, "create", f"{new_name} at ${addr:04X}: {reason}")
        self._layout_changed(proj["id"])
        return (f"\u2705 created: {new_name} at ${addr:04X}, {size} bytes; {end}. It's on the assembly track and goes "
                "to the queue for its own write-up (get_function shows it). If it's cut wrong, split_function or "
                "merge_function it.")

    def delete_function(self, agent: Agent, project: str | None, function: str, reason: str) -> str:
        """An agent removes a routine that isn't code (text, a table, sprite data): its bytes are recorded as data,
        with why. create_function brings it back. C64 only for now."""
        proj = self._c64_only(project, "delete_function")
        fn = self._function(function, project)
        reason = self._agent_reason(reason, 'what the bytes are, e.g. "sprite data: 63-byte rows read through $07F8"')
        held = self.store.one("SELECT agent_id FROM claims WHERE function_id=?", fn["id"])
        if held is not None and held["agent_id"] != agent.id:
            raise NetworkError(f"{fn['name']} is being worked on by {self._agent_name(held['agent_id'])}: leave a note "
                               "(add_note)")
        if fn["status"] == "documented" and fn["matched_agent_id"] != agent.id:
            raise NetworkError(f"{fn['name']} was documented as code by {self._agent_name(fn['matched_agent_id'])}: if "
                               "that's wrong, flag_for_review it so a person decides")
        rows = self.store.all("SELECT * FROM functions WHERE project_id=?", proj["id"])
        links = self._c64_links(proj, rows)
        callers = [r for r in rows if r["id"] != fn["id"] and any(i == fn["id"] for i, _h in links.get(r["id"], []))]
        known = [r["name"] for r in callers if r["status"] == "documented"]
        if known:
            raise NetworkError(f"{', '.join(known[:3])}{' and more' if len(known) > 3 else ''} documented as code that "
                               f"reaches {fn['name']}: if they're wrong, leave a note (add_note) so a person decides")
        flat, size, cpu = fn["rom_offset"] or 0, fn["size"] or 0, fn["vram"] or 0
        with self.store.tx() as db:
            db.execute("INSERT OR REPLACE INTO data_regions(project_id,rom_offset,size,kind,why) VALUES(?,?,?,?,?)",
                       (proj["id"], flat, size, "data", f"not code (deleted {fn['name']}, {agent.name}): {reason}"))
            for table in ("claims", "twin_misses", "notes"):
                db.execute(f"DELETE FROM {table} WHERE function_id=?", (fn["id"],))
            db.execute("DELETE FROM functions WHERE id=?", (fn["id"],))
            db.execute("DELETE FROM symbols WHERE project_id=? AND name=? AND kind='func'", (proj["id"], fn["name"]))
            self._event(db, proj["id"], agent.id, "delete", f"{fn['name']} at ${cpu:04X}: {reason}")
        self._layout_changed(proj["id"])
        still = [r["name"] for r in callers]
        return (f"\u2705 deleted: {fn['name']} is gone and its {size} bytes at ${cpu:04X} are recorded as data. "
                + (f"{', '.join(still[:3])}{' and more' if len(still) > 3 else ''} still reach those bytes as if they "
                   "were code: look at them when they come to you, they may not be code either. " if still else "")
                + f"If it was code after all, create_function(\"${cpu:04X}\", reason=...) brings it back.")


    # ------------------------------------------------------------------ cutting and joining routines by their bytes

    def _c64_split(self, agent: Agent, proj, fn, at: str, new_name: str) -> str:
        """split_function on the C64: cut a routine's bytes in two where an instruction starts. Both halves are on the
        assembly track; the first keeps the row."""
        m = re.match(r"^(?:0x|\$)?([0-9A-Fa-f]{1,8})$", at.strip())
        if not m:
            raise NetworkError("`at` must be the CPU address where the second function starts, like $4abc")
        addr = int(m.group(1), 16)
        lane = self._lane(proj, "6510")
        code, cpu = bytes(fn["target"]), fn["vram"] or 0
        off = addr - cpu
        if not 0 < off < len(code):
            raise NetworkError(f"0x{addr:04x} isn't inside {fn['name']} (0x{cpu:04x}, {len(code)} bytes)")
        if addr not in {a for a, _t, _n in lane.insns(code, cpu)}:
            raise NetworkError(f"0x{addr:04x} is in the middle of an instruction: cut where one starts (get_function "
                               "shows each instruction's address)")
        new_name = (new_name or lane.name((fn["rom_offset"] or 0) + off, cpu + off)).strip()
        if not self._free_name(proj["id"], new_name):
            raise NetworkError(f"`{new_name}` is not a free C identifier")
        with self.store.tx() as db:
            self._c64_cut(db, proj, lane, fn, off, new_name)
            self._event(db, proj["id"], agent.id, "split", f"{fn['name']} / {new_name}")
        self._layout_changed(proj["id"])
        return (f"\u2705 split: {fn['name']} is now {off} bytes; {new_name} at ${addr:04X} has {len(code) - off}. Both "
                f"are on the assembly track: continue documenting {fn['name']} (get_function shows its new "
                f"listing); {new_name} goes to the queue for its own write-up.")

    def _c64_cut(self, db, proj, lane, fn, off: int, new_name: str) -> None:
        """Cut a routine's bytes in two at byte `off` (an instruction's start), inside `db`'s transaction: the head
        keeps the row (its best source stays, as a start; its score is for other bytes), the tail is a new routine."""
        code, cpu, flat = bytes(fn["target"]), fn["vram"] or 0, fn["rom_offset"] or 0
        head, tail = code[:off], code[off:]
        hs, hmeta = self._c64_status(head, cpu, json.loads(fn["meta"] or "{}"))
        tail_meta = {"split_from": fn["name"], "c64_found": "split", "c64_why": f"split from {fn['name']} by an agent"}
        ts, tmeta = self._c64_status(tail, cpu + off, tail_meta)
        db.execute("UPDATE functions SET size=?, n_insns=?, target=?, relocs=?, asm=?, seed=NULL, best_score=NULL, "
                   "status=?, meta=?, matched_source=NULL, matched_agent_id=NULL, matched_at=NULL WHERE id=?",
                   (len(head), len(lane.insns(head, cpu)), head, json.dumps(lane.refs(head, cpu, flat)),
                    lane.listing(head, cpu), hs, hmeta, fn["id"]))
        db.execute("INSERT INTO functions(project_id,name,size,n_insns,target,relocs,asm,seed,unit,vram,rom_offset,status,"
                   "meta) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (proj["id"], new_name, len(tail), len(lane.insns(tail, cpu + off)), tail,
                    json.dumps(lane.refs(tail, cpu + off, flat + off)), lane.listing(tail, cpu + off), None, fn["unit"],
                    cpu + off, flat + off, ts, tmeta))
        db.execute("UPDATE symbols SET size=? WHERE project_id=? AND name=?", (len(head), proj["id"], fn["name"]))
        db.execute("INSERT OR REPLACE INTO symbols(project_id,name,address,size,kind) VALUES(?,?,?,?,?)",
                   (proj["id"], new_name, cpu + off, len(tail), "func"))

    def _c64_join(self, db, proj, lane, fn, nxt) -> None:
        """Join `nxt` (the routine right after `fn`) onto `fn`, inside `db`'s transaction: `fn` keeps the row, `nxt`'s
        notes move to it, and `nxt` is gone (its attempts stay in the history)."""
        cpu, flat = fn["vram"] or 0, fn["rom_offset"] or 0
        code = bytes(fn["target"]) + bytes(nxt["target"])
        status, meta = self._c64_status(code, cpu, json.loads(fn["meta"] or "{}"))
        db.execute("UPDATE functions SET size=?, n_insns=?, target=?, relocs=?, asm=?, seed=NULL, best_score=NULL, "
                   "status=?, meta=?, matched_source=NULL, matched_agent_id=NULL, matched_at=NULL WHERE id=?",
                   (len(code), len(lane.insns(code, cpu)), code, json.dumps(lane.refs(code, cpu, flat)),
                    lane.listing(code, cpu), status, meta, fn["id"]))
        db.execute("UPDATE notes SET function_id=? WHERE function_id=?", (fn["id"], nxt["id"]))
        db.execute("DELETE FROM claims WHERE function_id=?", (nxt["id"],))
        db.execute("DELETE FROM twin_misses WHERE function_id=?", (nxt["id"],))
        db.execute("DELETE FROM functions WHERE id=?", (nxt["id"],))
        db.execute("DELETE FROM symbols WHERE project_id=? AND name=?", (proj["id"], nxt["name"]))
        db.execute("UPDATE symbols SET size=? WHERE project_id=? AND name=?", (len(code), proj["id"], fn["name"]))

    def _c64_merge(self, agent: Agent, proj, fn) -> str:
        """merge_function on the C64: join `fn` with its neighbour when the split cut one routine in two (it runs on
        into the next, or jumps into it, or the one before does), and nothing else calls or jumps to the second half."""
        lane = self._lane(proj, "6510")
        flat = fn["rom_offset"] or 0

        def into(a, b) -> bool:  # does `a`'s code carry on into `b` (the routine right after it)?
            code, cpu = bytes(a["target"]), a["vram"] or 0
            return lane.falls_through(code, cpu) or lane.branches_into(code, cpu, b["vram"], b["vram"] + (b["size"] or 0))

        nxt = self.store.one("SELECT * FROM functions WHERE project_id=? AND rom_offset=?", proj["id"], flat + (fn["size"] or 0))
        prev = self.store.one("SELECT * FROM functions WHERE project_id=? AND rom_offset<? AND rom_offset+size=?",
                              proj["id"], flat, flat)
        if nxt is None and prev is None:
            raise NetworkError(f"no function sits right next to {fn['name']}: nothing to join")
        pair = (fn, nxt) if nxt is not None and into(fn, nxt) else (prev, fn) if prev is not None and into(prev, fn) else None
        if pair is None:
            raise NetworkError(f"{fn['name']} and the functions next to it are separate: each ends before the next "
                               "starts, and none jumps into another. They're functions of their own")
        first, second = pair
        for r in pair:
            held = self.store.one("SELECT a.name FROM claims c JOIN agents a ON a.id=c.agent_id WHERE c.function_id=? "
                                  "AND c.agent_id<>?", r["id"], agent.id)
            if held is not None:
                raise NetworkError(f"{r['name']} is being worked on by {held['name']}")
        callers = []
        for r in self.store.all("SELECT name, rom_offset, vram, relocs FROM functions WHERE project_id=? AND id NOT IN "
                                "(?, ?) AND relocs LIKE ?", proj["id"], first["id"], second["id"], f"%{second['vram']}]%"):
            for ref in json.loads(r["relocs"] or "[]"):
                if ref[2] == second["vram"] and lane.flat_of(ref[2], (r["rom_offset"] or 0) + ref[0],
                                                             (r["vram"] or 0) + ref[0]) == second["rom_offset"]:
                    callers.append(r["name"])
                    break
        if callers:
            raise NetworkError(f"{second['name']} is called or jumped to from {', '.join(callers[:3])}"
                               f"{' and more' if len(callers) > 3 else ''}: it's a function of its own")
        with self.store.tx() as db:
            self._c64_join(db, proj, lane, first, second)
            self._event(db, proj["id"], agent.id, "merge", f"{second['name']} into {first['name']}")
        self._layout_changed(proj["id"])
        size = (first["size"] or 0) + (second["size"] or 0)
        return (f"\u2705 merged: {second['name']} is part of {first['name']} now ({size} bytes). Document it as one "
                f"routine (get_function shows the joined listing); if it still runs on into the next one, "
                f"merge_function again.")

    # ------------------------------------------------------------------ what a routine leads into


    def _c64_links(self, proj, rows) -> dict[int, list[tuple[int, str]]]:
        """How each C64 routine leads into others, read from its bytes (worked out each time, so splits, merges and
        set-asides never leave it stale): a jsr or jmp to another routine's start, a jump or branch into the middle of
        one, and running on into the routine right after it (no rts, rti or jmp at its end). {id: [(other id, how)]}"""
        import bisect

        lane = self._lane(proj, "6510")
        spans = sorted((r["vram"], r["vram"] + (r["size"] or 0), r["id"]) for r in rows if r["vram"] is not None)
        los = [s[0] for s in spans]
        widest = max((hi - lo for lo, hi, _i in spans), default=0)
        at_flat = {r["rom_offset"]: r for r in rows if r["rom_offset"] is not None}
        out: dict[int, list[tuple[int, str]]] = {}
        for r in rows:
            links: list[tuple[int, str]] = []
            code, cpu = bytes(r["target"] or b""), r["vram"]
            if code and cpu is not None:
                for _a, text, _n in lane.insns(code, cpu):
                    text = text.strip()
                    kind, target = lane.flow(text)
                    if kind not in ("call", "jump", "cjump") or target is None or cpu <= target < cpu + len(code):
                        continue
                    k = bisect.bisect_right(los, target) - 1
                    while k >= 0 and spans[k][0] >= target - widest:
                        lo, hi, i = spans[k]
                        k -= 1
                        if i == r["id"] or not lo <= target < hi:
                            continue
                        if target == lo:
                            how = "calls it" if kind == "call" else "jumps to it" if kind == "jump" else f"`{text}` branches to it"
                        else:
                            how = f"`{text}` goes into it, {target - lo} bytes in"
                        links.append((i, how))
                if r["rom_offset"] is not None and lane.falls_through(code, cpu):
                    nxt = at_flat.get(r["rom_offset"] + (r["size"] or 0))
                    if nxt is not None and nxt["id"] != r["id"] and lane.bank(nxt["rom_offset"]) == lane.bank(r["rom_offset"]):
                        links.append((nxt["id"], "runs on into it: no rts, rti or jmp at the end"))
            out[r["id"]] = links
        return out

    def _c64_calls(self, proj, rows) -> dict[int, set[int]]:
        """The routines each C64 routine depends on: what it calls, jumps or branches into, or runs on into."""
        return {k: {i for i, _how in v} for k, v in self._c64_links(proj, rows).items()}

    def _c64_bottom_up(self, db, proj, agent: Agent, cands: list) -> list:
        """C64 routines in the order to document them: those whose callees are all documented (or set aside) first, so
        leaves come before their callers; among them a caller of the routine this agent just documented (walking back
        up its call chain), then the smallest. Routines the function finder followed to come before the ones it
        guessed (probable): those are the program's known code, and nothing known calls a guessed one. Call loops leave
        none ready: then the fewest undocumented callees."""
        rows = db.execute("SELECT * FROM functions WHERE project_id=?", (proj["id"],)).fetchall()
        calls = self._c64_calls(proj, rows)
        pending = {r["id"] for r in rows if self.asm_track(r)}
        last = db.execute("SELECT detail FROM events WHERE project_id=? AND agent_id=? AND kind='documented' "
                          "ORDER BY id DESC LIMIT 1", (proj["id"], agent.id)).fetchone()
        last_id = next((r["id"] for r in rows if last is not None and r["name"] == last["detail"]), None)
        released = {e["detail"] for e in db.execute("SELECT detail FROM events WHERE project_id=? AND agent_id=? AND "
                                                    "kind='release'", (proj["id"], agent.id)).fetchall()}

        def key(r):
            todo = len(calls.get(r["id"], set()) & pending)
            guessed = json.loads(r["meta"] or "{}").get("c64_found") == "probable"  # certain ones first
            return (r["abandons"] >= GIVEN_UP, r["name"] in released, guessed, todo > 0, todo,
                    last_id not in calls.get(r["id"], set()), r["n_insns"] or 0, r["rom_offset"] or 0)

        return sorted(cands, key=key)

    def _c64_callee_lines(self, proj, fn) -> list[str]:
        """What a C64 routine calls or runs into, how, and what's known of each: the comment of a documented one, so it
        isn't reopened; and what to do when it runs on into the next routine."""
        rows = self.store.all("SELECT * FROM functions WHERE project_id=?", proj["id"])
        by = {r["id"]: r for r in rows}
        hows: dict[int, list[str]] = {}
        for i, how in self._c64_links(proj, rows).get(fn["id"], []):
            if how not in hows.setdefault(i, []):
                hows[i].append(how)
        out, runs_on = [], None
        for i in sorted(hows, key=lambda i: by[i]["vram"] or 0):
            r = by[i]
            if any(h.startswith("runs on") for h in hows[i]):
                runs_on = r
            at = f"- {r['name']} at ${r['vram'] or 0:04X} ({'; '.join(hows[i])})"
            if r["status"] == "documented":
                said = next((ln.strip().lstrip(";").strip() for ln in (r["matched_source"] or "").splitlines()
                             if ln.strip().startswith(";")), "")
                out.append(f"{at}: documented" + (f": {said[:200]}" if said else ""))
            elif self.asm_track(r):
                out.append(f"{at}: not documented yet")
            else:
                out.append(f"{at}: set aside ({r['status']})")
        if runs_on is not None:
            n = runs_on["name"]
            out += ["", f"It runs on into {n}. If nothing else calls {n}, the two are one routine cut in two: join them "
                        f"with merge_function(\"{fn['name']}\") and document the joined routine. If something else "
                        f"does (merge_function will say so), this is a second way into {n}: document just these bytes "
                        f"and say that it carries on into {n}."]
        return out


    def _names_used(self, proj, text: str, most: int = 30) -> list[str]:
        """One line each for the names a listing uses that the project's symbol table describes (hardware registers,
        ROM calls, names agents gave with a description), in the order they first appear: so the model reading
        `lda CIA2_ICR` is told what CIA2_ICR is without opening the whole header."""
        words = list(dict.fromkeys(re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", text)))
        found: dict = {}
        for i in range(0, len(words), 400):
            part = words[i:i + 400]
            for r in self.store.all(f"SELECT name, address, preview FROM symbols WHERE project_id=? AND preview IS NOT "
                                    f"NULL AND preview != '' AND name IN ({','.join('?' * len(part))})",
                                    proj["id"], *part):
                found.setdefault(r["name"], r)
        return [f"- `{n}` (${found[n]['address']:04X}): {' '.join(found[n]['preview'].split())}"
                for n in words if n in found][:most]

    def _c64_off_track(self, function: str, project: str | None) -> str:
        """Why a Commodore 64 routine that isn't on the assembly track can't be compiled: the track has no C, so
        nothing on it may fall through to the C compiler. Empty for anything else."""
        try:
            fn = self._function(function, project)
        except NetworkError:
            return ""
        proj = self.store.one("SELECT arch FROM projects WHERE id=?", fn["project_id"])
        if not proj or proj["arch"] != "6510":
            return ""
        name = fn["name"]
        if fn["status"] == "documented":
            return f"`{name}` is already documented in assembly, so there's nothing to compile: claim_function for the next routine"
        why = set_aside_reason(fn["meta"]) or fn["status"]
        return (f"`{name}` isn't a routine to document ({why}), and a Commodore 64 project has no C to compile: "
                "claim_function for the next routine")

    def _c64_free(self, proj, fn) -> list[tuple[int, int]]:
        """Stretches no routine and no data holds that a C64 routine branches or jumps into: (start, end), bounded by
        the routines around them, and short (a missed routine's worth of bytes, not empty memory)."""
        from ..rom import mos6502

        cpu, code = fn["vram"] or 0, bytes(fn["target"] or b"")
        shift = (fn["rom_offset"] or 0) - cpu
        spans = [(r["vram"], r["vram"] + (r["size"] or 0)) for r in self.store.all(
            "SELECT vram, size FROM functions WHERE project_id=? AND vram IS NOT NULL", proj["id"])]
        spans += [(r["rom_offset"] - shift, r["rom_offset"] - shift + (r["size"] or 0)) for r in self.store.all(
            "SELECT rom_offset, size FROM data_regions WHERE project_id=?", proj["id"])]
        out, off = [], 0
        while off < len(code):
            text, ln = mos6502.decode(code[off:off + 3], cpu + off)
            _kind, t = mos6502.flow(text)
            off += max(ln, 1)
            if t is None or cpu <= t < cpu + len(code) or any(lo <= t < hi for lo, hi in spans):
                continue
            lo = max((hi for _lo, hi in spans if hi <= t), default=None)
            hi = min((lo2 for lo2, _hi in spans if lo2 > t), default=None)
            if lo is not None and hi is not None and hi - lo <= self.CREATE_LONGEST and (lo, hi) not in out:
                out.append((lo, hi))
        return out

    def _c64_start_notes(self, proj, fn, limit: int = 64) -> list[str]:
        """c64_asm.start_notes for a routine the finder didn't follow to: whether it starts inside an instruction of the
        bytes right after the routine before it (within ``limit`` bytes, with no data between)."""
        from ..rom import c64_asm

        cpu = fn["vram"]
        if cpu is None:
            return []
        prev = max((r["vram"] + (r["size"] or 0) for r in self.store.all(
            "SELECT vram, size FROM functions WHERE project_id=? AND id<>? AND vram IS NOT NULL", proj["id"], fn["id"])
            if r["vram"] + (r["size"] or 0) <= cpu), default=None)
        if prev is None or not 0 < cpu - prev <= limit:
            return []
        shift = (fn["rom_offset"] or 0) - cpu
        if self.store.one("SELECT 1 FROM data_regions WHERE project_id=? AND rom_offset<? AND rom_offset+size>?",
                          proj["id"], cpu + shift, prev + shift):
            return []  # known data in between: not code that runs on into this one
        before = self.reader(proj)(prev, cpu - prev) or b""
        if len(before) != cpu - prev:
            return []
        return c64_asm.start_notes(fn["name"], cpu, before, bytes(fn["target"] or b""))

    def _c64_seen(self, proj, fn) -> dict:
        """How the rest of a C64 program sees a routine, for c64_asm.data_notes: how many calls, jumps and branches in
        other routines reach its start, and which other routines have exactly its bytes."""
        cpu, code = fn["vram"] or 0, bytes(fn["target"] or b"")
        callers, twins = 0, []
        for r in self.store.all("SELECT id, vram, size, relocs, target FROM functions WHERE project_id=? AND id<>?",
                                proj["id"], fn["id"]):
            callers += sum(1 for ref in json.loads(r["relocs"] or "[]") if ref[1] == 10 and ref[2] == cpu)
            if len(code) >= 6 and bytes(r["target"] or b"") == code and r["vram"] is not None:
                twins.append(r["vram"])
        return {"callers": callers, "twins": sorted(twins)}


    # ------------------------------------------------------------------ labels written in the header

    _C64_DEFINE = re.compile(r"^[ \t]*#define[ \t]+([A-Za-z_]\w*)[ \t]+(?:0x|\$)([0-9A-Fa-f]{1,4})\b", re.MULTILINE)

    def regression_test(self, proj, header, sources=None, only=None, header_for=None, symbols=None):
        """A C64 project has no C: nothing compiles against its header, and documented routines are judged by their
        own assembly against the symbol table, so a header edit has nothing to break."""
        if self.cfg(proj).get("platform") == "c64":
            return []
        return super().regression_test(proj, header, sources, only, header_for, symbols)

    def _c64_header_names(self, proj) -> str:
        """A C64 header's `#define wName 0x7322` lines become labels (the symbol table the assembly judge, the
        listings and read_data use), for names the project doesn't have yet. Says which were added."""
        header = self._context(proj["id"])["header"]
        have = {r["name"] for r in self.store.all("SELECT name FROM symbols WHERE project_id=?", proj["id"])}
        added = []
        with self.store.tx() as db:
            for m in self._C64_DEFINE.finditer(header):
                name, addr = m.group(1), int(m.group(2), 16)
                if name in have:
                    continue
                db.execute("INSERT OR IGNORE INTO symbols(project_id,name,address,size,kind) VALUES(?,?,?,?,?)",
                           (proj["id"], name, addr, 1, "data"))
                have.add(name)
                added.append(f"{name} = ${addr:04X}")
        if not added:
            return ""
        for key in [k for k in self._syms if k == proj["id"] or (isinstance(k, tuple) and k[0] == proj["id"])]:
            self._syms.pop(key, None)
        self._xrefs.pop(proj["id"], None)
        return " New labels: " + ", ".join(added) + "; routines and read_data use them now."

    def _asm_only(self, proj, cfg: dict) -> dict | None:
        """For a project written only in assembly (the C64): the hand-written routines still to document, by count and
        bytes. What's set aside as not code, or for a person to review, is in neither these nor the documented ones."""
        if cfg.get("platform") != "c64":
            return None
        rows = self.store.all("SELECT status, size, meta FROM functions WHERE project_id=? AND status='asm'", proj["id"])
        left = [r for r in rows if self.asm_track(r)]
        return {"to_document": len(left), "to_document_bytes": sum(r["size"] or 0 for r in left)}
