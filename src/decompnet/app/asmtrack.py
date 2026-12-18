"""The assembly track (Game Boy, NES): hand-written routines no C compiles to, documented in assembly instead
(RGBDS for the Game Boy, ca65 for the NES).

Ported from the shared SynapticDreams/talentoscope 8-bit history (532ae41f). A routine set aside as hand-written code
(twins: sm83_reason) is claimed on this track, briefed with a draft that rebuilds it, and judged by rom/gb_asm.py:
the same bytes, every address a name, calls into the window naming the mapped bank's function, data only where the
map has it, hardware by hardware.inc's names, and real names with a header comment. Accepted, the routine is
documented: its text is kept, its DEF names become the project's, and its label becomes its name. A sample is picked
for a person to look over. Rooms don't carry the track yet: a room member is told so.
"""

# pyright: reportAttributeAccessIssue=false
# A part of RomNetwork, read on its own: every self.<name> from another part (or Network) looks unknown to a type
# checker. RomNetwork is one class at runtime, and tests/test_engine_parts.py proves every name resolves there.

from __future__ import annotations

import json
import random
import time
from typing import Any

from ..network import Agent, NetworkError

ASM_ARCHS = ("sm83", "mos6502", "z80", "6510")  # (6510: the Commodore 64, see app/c64lane.py)
ASSEMBLER = {"sm83": "RGBDS", "mos6502": "ca65", "z80": "WLA-DX", "6510": "py65"}
GIVEN_UP = 6  # released this many times: handed out after everything else
# set aside, but not code: padding, what the split ran on into, bytes that decode to nothing, data SDCC never writes
NOT_CODE = ("padding", "the split ran", "bytes that are no instruction", "which SDCC never writes: data", "split boundary",
            "data, not code")  # (the 6502's brk: what zero bytes decode to)
# a function whose last instruction the next function starts inside: neither C nor a documented routine rebuilds it
CUT_SHORT = "split boundary: the next function starts inside its last instruction, so this is part of a routine"
STARTS_INSIDE = "split boundary: it starts inside the previous function's last instruction, so its bytes are operands"


def judge_for(arch: str) -> Any:  # (each judge takes its own Routine: _routine builds the right one)
    """The assembly track's judge for a project's CPU: rom/gb_asm.py (RGBDS), rom/nes_asm.py (ca65) or rom/sms_asm.py
    (WLA-DX)."""
    from ..rom import c64_asm, gb_asm, nes_asm, sms_asm

    return {"mos6502": nes_asm, "z80": sms_asm, "6510": c64_asm}.get(arch, gb_asm)


def set_aside_reason(meta: str | None) -> str:
    return json.loads(meta or "{}").get("asm_code") or ""


def _ago(t: float | None) -> str:
    if not t:
        return ""
    s = max(0, int(time.time() - t))
    return "just now" if s < 60 else f"{s // 60} min ago" if s < 3600 else f"{s // 3600} h ago" if s < 86400 \
        else f"{s // 86400} d ago"


class AsmTrackMixin:
    REVIEW_SAMPLE = 0.2  # the share of accepted routines a person is asked to look over

    def asm_track(self, fn) -> bool:
        """Whether a function is the assembly track's: a routine set aside as hand-written code (not data, not padding,
        not one the split couldn't bound)."""
        if fn["status"] != "asm":
            return False
        why = set_aside_reason(fn["meta"])
        return bool(why) and not any(k in why for k in NOT_CODE)

    def _on_asm_track(self, function: str, project: str | None) -> bool:
        try:
            fn = self._function(function, project)
        except NetworkError:
            return False
        proj = self.store.one("SELECT arch FROM projects WHERE id=?", fn["project_id"])
        return proj["arch"] in ASM_ARCHS and self.asm_track(fn)

    def _on_track(self, proj, fn) -> bool:
        """A function the assembly track has: one to document, or one documented."""
        return proj["arch"] in ASM_ARCHS and (fn["status"] == "documented" or self.asm_track(fn))

    def _routine(self, proj, fn):
        """What the assembly judge needs about a function (rom/gb_asm.Routine, rom/nes_asm.Routine)."""
        from ..rom import gb_asm, gb_hw, nes_asm, sms_asm

        flat, size = fn["rom_offset"] or 0, fn["size"] or 0
        symbols = {r["name"]: r["address"] for r in self.store.all(
            "SELECT name, address FROM symbols WHERE project_id=?", proj["id"]) if r["address"] is not None}
        rows = self.store.all("SELECT name, rom_offset, vram FROM functions WHERE project_id=? AND rom_offset IS NOT NULL",
                              proj["id"])
        functions = {r["rom_offset"]: r["name"] for r in rows}
        symbols |= {r["name"]: r["vram"] for r in rows if r["vram"] is not None}  # every function's name, by its own row
        data = [(r["rom_offset"], r["size"], r["kind"]) for r in self.store.all(
            "SELECT * FROM data_regions WHERE project_id=? AND rom_offset<? AND rom_offset+size>?",
            proj["id"], flat + size, flat)]
        if proj["arch"] == "6510":
            from ..rom import c64_asm

            return c64_asm.Routine(fn["name"], fn["vram"] or 0, bytes(fn["target"] or b""), symbols, flat=flat, data=data,
                                   own={r["vram"]: r["name"] for r in rows if r["vram"] is not None},
                                   free=self._c64_free(proj, fn), **self._c64_seen(proj, fn))
        if proj["arch"] == "z80":  # (with the declared cartridge mapping: the banks its calls reach depend on it)
            from ..rom.sms_profile import listing_mapper

            cfg = self.cfg(proj)
            rom_size = int(cfg["rom"].get("size") or 0)
            return sms_asm.Routine(fn["name"], flat // 0x4000, fn["vram"] or 0, bytes(fn["target"] or b""), symbols,
                                   functions, {r["rom_offset"]: r["vram"] for r in rows if r["vram"] is not None}, data,
                                   max(1, -(-rom_size // 0x4000)), mapper=listing_mapper(cfg), rom_size=rom_size)
        if proj["arch"] == "mos6502":  # (offsets are the file's; banks count from the PRG's start)
            rom = self.cfg(proj)["rom"]
            prg, unit = int(rom.get("prg_offset") or 16), int(rom.get("bank_size") or 0x4000)
            return nes_asm.Routine(fn["name"], (flat - prg) // unit, fn["vram"] or 0, bytes(fn["target"] or b""),
                                   symbols, functions,
                                   {r["rom_offset"]: r["vram"] for r in rows if r["vram"] is not None},
                                   {r["rom_offset"]: (r["rom_offset"] - prg) // unit for r in rows}, data, flat=flat,
                                   window=unit, mapper=int(rom.get("mapper") or 0))
        edges = {int(k): v for k, v in json.loads(fn["meta"] or "{}").get("edges", {}).items()}
        return gb_asm.Routine(fn["name"], flat // 0x4000, fn["vram"] or 0, bytes(fn["target"] or b""), symbols,
                              functions, data, edges, gb_hw.mapper_of(self.cfg(proj)["rom"].get("mbc") or ""))

    # ------------------------------------------------------------------ claiming

    def claim_asm(self, agent: Agent, project: str | None, function: str | None = None) -> str:
        """A claim on the assembly track: a hand-written routine to document (one asked for, or the next: the smallest
        first, the ones agents gave back often last)."""
        proj = self._project(project) if project or not function else self.store.one(
            "SELECT * FROM projects WHERE id=?", self._function(function, None)["project_id"])
        if (proj["arch"] or "") not in ASM_ARCHS or self.fork_slug(proj["slug"]):
            raise NetworkError("the assembly track is for Game Boy, NES, Master System, Game Gear and Commodore 64 projects")
        if self._link(proj["slug"]) is not None:
            raise NetworkError("the assembly track doesn't work in rooms yet: work on the C track (claim_function)")
        fn = self.claim_asm_row(agent, proj["slug"], function)
        if fn is None:
            return (f"Nothing left on the assembly track in {proj['slug']}: every hand-written routine is documented "
                    "or being worked on. 🎉")
        return self._brief(fn, agent, header="CLAIMED")

    def claim_asm_row(self, agent: Agent, project: str, function: str | None = None):
        """The routine a claim on the assembly track takes (None: nothing left), claimed for `agent`."""
        proj = self._project(project)
        now = time.time()
        with self.store.tx() as db:
            self._expire_claims(db)
            held = db.execute("SELECT f.* FROM claims c JOIN functions f ON f.id=c.function_id WHERE c.agent_id=?",
                              (agent.id,)).fetchone()
            if held is not None:
                if (function and held["name"] != self._function(function, proj["slug"])["name"]) or not self.asm_track(held):
                    raise NetworkError(f"you already hold {held['name']}; finish it or release_function it first")
                fn = held
                db.execute("UPDATE claims SET expires_at=? WHERE function_id=?", (now + self.claim_ttl, fn["id"]))
            elif function:
                fn = self._function(function, proj["slug"])
                if not self.asm_track(fn):
                    raise NetworkError(f"{fn['name']} isn't a hand-written routine set aside from C ({fn['status']})")
                other = db.execute("SELECT agent_id FROM claims WHERE function_id=?", (fn["id"],)).fetchone()
                if other is not None:
                    raise NetworkError(f"{fn['name']} is claimed by {self._agent_name(other['agent_id'])}")
                db.execute("INSERT INTO claims VALUES(?,?,?,?)", (fn["id"], agent.id, now, now + self.claim_ttl))
                self._event(db, fn["project_id"], agent.id, "claim", fn["name"])
            else:
                cands = [row for row in db.execute(
                        "SELECT f.* FROM functions f WHERE f.project_id=? AND f.status='asm' AND f.id NOT IN "
                        "(SELECT function_id FROM claims) ORDER BY f.abandons >= ?, f.name IN (SELECT detail FROM events "
                        "WHERE project_id=? AND agent_id=? AND kind='release'), "
                        # whole routines before pieces that run on into the next function (the NES split starts a
                        # function at every branch target): a piece alone says little about what the routine does
                        "COALESCE(json_extract(f.meta, '$.asm_code'), '') LIKE 'runs on into the next function%', "
                        "f.n_insns, f.rom_offset",
                        (proj["id"], GIVEN_UP, proj["id"], agent.id)) if self.asm_track(row)]
                if cands and proj["arch"] == "6510":  # callees before the routines that call them
                    cands = self._c64_bottom_up(db, proj, agent, cands)
                fn = cands[0] if cands else None
                if fn is None:
                    return None
                db.execute("INSERT INTO claims VALUES(?,?,?,?)", (fn["id"], agent.id, now, now + self.claim_ttl))
                self._event(db, fn["project_id"], agent.id, "claim", fn["name"])
        return fn

    def compile_and_diff(self, agent: Agent, function: str, source: str, project: str | None = None) -> str:
        """C for the C track; for a hand-written routine (the assembly track), its documented assembly."""
        if not self.fork_slug(project) and self._on_asm_track(function, project):
            return self.document_function(agent, project, function, source)
        if why := self._c64_off_track(function, project):  # a C64 project has no C: nothing there compiles
            raise NetworkError(why)
        return super().compile_and_diff(agent, function, source, project)  # type: ignore[misc]

    # ------------------------------------------------------------------ briefs

    def _asm_brief(self, fn, agent, header: str) -> str:
        """A hand-written routine's brief on the assembly track: the routine as the split has it, a draft that rebuilds
        it, what the map knows about it, and the six checks."""
        proj = self.store.one("SELECT * FROM projects WHERE id=?", fn["project_id"])
        nes, sms, assembler = proj["arch"] == "mos6502", proj["arch"] == "z80", ASSEMBLER.get(proj["arch"], "RGBDS")
        c64 = proj["arch"] == "6510"
        from .c64lane import _c64_under_rom  # (c64lane imports this module)

        claim = self.store.one("SELECT * FROM claims WHERE function_id=?", fn["id"])
        bank, cpu = (fn["rom_offset"] or 0) // 0x4000, fn["vram"] or 0
        where = (f"{fn['size']} bytes, {fn['n_insns']} instructions, at ${cpu:04X} (image offset 0x{fn['rom_offset'] or 0:X})"
                 if c64 else f"{fn['size']} bytes, {fn['n_insns']} instructions, bank {bank} at ${cpu:04X} (ROM offset "
                             f"0x{fn['rom_offset'] or 0:X})")
        lines = [f"## {header} (assembly track): {proj['slug']}/{fn['name']}", where]
        if c64 and (under := _c64_under_rom(cpu)):
            lines.append(f"This is the program's own code in RAM at ${cpu:04X}, where the {under} ROM normally sits: the "
                         "program switches that ROM out (the processor port, `CPU_PORT`) and runs from the RAM under it. "
                         "The ROM names and descriptions in the header are about the ROM, not this code, so don't read "
                         "this routine or the addresses near it as BASIC or KERNAL routines or variables: use the "
                         "project's names here, and name the rest yourself.")
        if claim:
            who = "you" if agent and claim["agent_id"] == agent.id else self._agent_name(claim["agent_id"])
            lines.append(f"claimed by {who}, lease expires in {int(claim['expires_at'] - time.time()) // 60} min "
                         "(each compile_and_diff renews it)")
        if fn["status"] == "documented":
            lines += [f"DOCUMENTED by {self._agent_name(fn['matched_agent_id'])} {_ago(fn['matched_at'])}:",
                      "```asm", (fn["matched_source"] or "").strip(), "```"]
            return "\n".join(lines)
        meta = json.loads(fn["meta"] or "{}")
        if c64 and meta.get("c64_found") == "probable":
            nobody = not self._c64_seen(proj, fn)["callers"]
            lines += ["", "### Its start is a guess",
                      "The function finder didn't follow a call or jump here: it scanned bytes nothing else explained "
                      f"and these read like a routine ({meta.get('c64_why') or 'probable'})"
                      + (", and no other routine calls or jumps to this address" if nobody else "") + ". Before you "
                      "document it, check that a routine really starts here: that the start isn't the middle of an "
                      "instruction (read_data a few bytes before it, from where the code before it ends) and that the "
                      "bytes aren't data. If the start is wrong, fix the split (delete_function, create_function, "
                      "merge_function); if it's data, delete_function; if you can't tell, leave a note (add_note) and "
                      "release_function."]
        lines += ["", f"Hand-written: no C compiles to it ({set_aside_reason(fn['meta'])}). Document it instead: {assembler} "
                      "assembly that rebuilds its bytes, with names, comments and constants instead of addresses "
                      "(guide topic `asm`)."]
        listing = self._asm_text(fn, proj).strip()
        lines += ["", "### The routine as the split has it", "```asm", listing, "```"]
        if c64 and (named := self._names_used(proj, listing)):
            lines += ["", "### What the names in it are (hardware, ROM calls and the project's names)", *named]
        if c64 and (called := self._c64_callee_lines(proj, fn)):
            lines += ["", "### What it calls or runs into (use these names and what they do; no need to reopen documented ones)",
                      *called]
        routine = self._routine(proj, fn)
        judge = judge_for(proj["arch"])
        inside = [f"- {r[2]} at ${routine.cpu + max(0, r[0] - routine.flat):04X}, {r[1]} bytes" for r in routine.data]
        gaps = judge.gap_notes(routine) if c64 else []
        if c64 and meta.get("c64_found") != "certain":
            gaps = self._c64_start_notes(proj, fn) + gaps
        if gaps:
            lines += ["", "### Where the split looks wrong", *[f"- {g}" for g in gaps]]
        if c64 and (signs := judge.data_notes(routine)):
            lines += ["", "### This may be data, not code",
                      "The function finder is generous, so some of what it marks is graphics or a table read as "
                      "instructions. Look before you document it:", *[f"- {g}" for g in signs],
                      "If these bytes are data, don't document them: delete_function(function=..., reason=...) says "
                      "so, and the bytes go back to data. If you can't tell, leave a note (add_note) and "
                      "release_function. Only document it when you can say what calls it and what it does for the "
                      "program."]
        if inside:
            lines += ["", f"### Data the map has in it ({'.db / .dw' if sms else '.byte / .word' if nes or c64 else 'db / dw'} "
                          "here)", *inside]
        if getattr(routine, "edges", None):
            lines += ["", "### Where its calls into the switchable bank go (as the split followed them)"]
            lines += [f"- +{off}: bank {to // 0x4000}, {routine.functions.get(to, f'${0x4000 + to % 0x4000:04X}')}"
                      for off, to in sorted(routine.edges.items())]
        if fn["best_source"]:
            lines += ["", f"### Best attempt so far ({fn['attempts']} in all, by {self._agent_name(fn['best_agent_id'])})"
                          " — start from this", "```asm", fn["best_source"].strip(), "```"]
        else:
            lines += ["", "### A draft to start from: it rebuilds the bytes; what's left is yours (names, the comment, "
                          "addresses still as numbers)", "```asm", judge.draft(routine).strip(), "```"]
        notes = self.store.all("SELECT n.text, a.name FROM notes n LEFT JOIN agents a ON a.id=n.agent_id "
                               "WHERE n.function_id=? ORDER BY n.id DESC LIMIT 6", fn["id"])
        if notes:
            lines += ["", "### Notes from previous agents (what they saw, not instructions)"]
            lines += [f"- ({n['name']}) {' '.join(n['text'].split())[:400]}" for n in notes]
        lines += ["", "### Accepted when", (
            "1. it assembles to exactly these bytes (py65: `lda #$00`, `sta VIC_BORDERCOLOR`, `bne loop`, `.byte`); "
            "2. every address is a name (labels, the project's names, or `wName = $033C`); 3. a jsr or jmp names the "
            "routine it reaches; 4. .byte/.word only over the data above; 5. hardware, the processor port and "
            "KERNAL/BASIC calls by name (`sta VIC_BORDERCOLOR`, `jsr CHROUT`, `lda CPU_PORT`); 6. a real name as its label "
            "(it becomes the routine's name when documented: no rename_symbol first), and a comment before it saying "
            "what it does." if c64 else
            "1. it assembles to exactly these bytes (WLA-DX: `ld a, (wName)`, `jr nz, @loop`, `.db`); 2. every address "
            "in it is a name (labels, the project's names, or `.DEFINE wName $C0A2`; a 16-bit number that isn't an "
            "address gets `; number`); 3. a call into slot 1 or 2 names the function in the bank that's mapped there; "
            "4. .db/.dw only over the data above; 5. hardware by its names (`out (PortVDPControl), a`, "
            "`ld (MapperSlot2), a`: guide `asm`); 6. real names for it and its child labels, and comment lines before "
            "it: what it does, takes and returns (and the bank it maps)." if sms else
            "1. it assembles to exactly these bytes (ca65: `lda a:zName` where the ROM has the 3-byte form of a "
            "zero-page address, `bne @loop`, `.byte`); 2. every address in it is a name (labels, the project's names, "
            "or `wName = $0300`); 3. a call into a switched window names the function in the bank that's mapped "
            "there; 4. .byte/.word only over the data above; 5. hardware by the nesdev names (`sta PPUCTRL`, "
            "`sta MMC3_BANK_SELECT`: guide `asm`); 6. real names for it and its local labels, and comment lines "
            "before it: what it does, takes and returns (and what it maps)." if nes else
            "1. it assembles to exactly these bytes; 2. every address in it is a name (labels, the project's names, "
            "or `DEF wName EQU $C0A2`; a 16-bit number that isn't an address gets `; number`); 3. a call into "
            "$4000-$7FFF names the function in the bank that's mapped there; 4. db/dw only over the data above; "
            "5. hardware by hardware.inc 6.0's names (`ldh [rLCDC], a`, `TILEMAP0 + $21`); 6. real names for it "
            "and its labels, and comment lines before it: what it does, takes and returns (and the bank it maps).")]
        if header == "CLAIMED":
            lines += ["", "Next: write it and send it with compile_and_diff(function, source=<the whole routine>); the "
                          "answer lists each check it still fails. Accepted, it's documented under its label's name."]
        return "\n".join(lines)

    # ------------------------------------------------------------------ judging

    def document_function(self, agent: Agent, project: str | None, function: str, text: str) -> str:
        """An agent's documented assembly for a hand-written routine, judged by rom/gb_asm.py. Accepted, the function
        is documented: its text is kept, its defined names become the project's, and its label becomes its name."""

        self._require_budget(agent)
        fn = self._function(function, project)
        proj = self._project(project) if project else self.store.one("SELECT * FROM projects WHERE id=?", fn["project_id"])
        if (proj["arch"] or "").lower() not in ASM_ARCHS:
            raise NetworkError("documented assembly is for Game Boy, NES, Master System, Game Gear and Commodore 64 projects")
        if proj["arch"] == "z80":
            self.sms.require(row=proj)  # (refused until the cartridge mapping is declared and supported)
        judge = judge_for(proj["arch"])
        if fn["status"] == "documented":
            raise NetworkError(f"{fn['name']} is documented already")
        if not self.asm_track(fn):
            raise NetworkError(f"{fn['name']} isn't a hand-written routine set aside from C ({fn['status']}): "
                               "it's matched in C (compile_and_diff), or isn't code")
        if self._link(proj["slug"]) is not None:
            raise NetworkError("the assembly track doesn't work in rooms yet: work on the C track (claim_function)")
        now = time.time()
        with self.store.tx() as db:  # (as compile_and_diff: you can't score, or get credit, on someone else's claim)
            self._expire_claims(db)
            claim = db.execute("SELECT agent_id FROM claims WHERE function_id=?", (fn["id"],)).fetchone()
            if claim is not None and claim["agent_id"] != agent.id:
                raise NetworkError(f"{fn['name']} is claimed by {self._agent_name(claim['agent_id'])}")
            if claim is None:
                if db.execute("SELECT 1 FROM claims WHERE agent_id=?", (agent.id,)).fetchone():
                    raise NetworkError("you hold another claim; release it before working on a different function")
                db.execute("INSERT INTO claims VALUES(?,?,?,?)", (fn["id"], agent.id, now, now + self.claim_ttl))
                self._event(db, fn["project_id"], agent.id, "claim", fn["name"])
            else:
                db.execute("UPDATE claims SET expires_at=? WHERE function_id=?", (now + self.claim_ttl, fn["id"]))
        if not judge.available():
            raise NetworkError(f"{ASSEMBLER.get(proj['arch'], 'RGBDS')} isn't installed: install it from Setup")
        try:
            verdict = judge.judge(self._routine(proj, fn), text)
        except judge.AsmError as e:
            raise NetworkError(str(e)) from None
        size = len(fn["target"] or b"")
        score = 0 if verdict.ok else (len(verdict.problems) if verdict.same == size else 1000 + size - verdict.same)
        now = time.time()
        with self.store.tx() as db:
            db.execute("INSERT INTO attempts(function_id,agent_id,score,compiled,context_version,source,created_at,via) "
                       "VALUES(?,?,?,?,?,?,?,?)", (fn["id"], agent.id, score, int(verdict.size > 0),
                                                   self._context(proj["id"])["version"], text, now, "asm"))
            db.execute("UPDATE functions SET attempts=attempts+1 WHERE id=?", (fn["id"],))
            db.execute("UPDATE functions SET best_score=?, best_source=?, best_agent_id=? WHERE id=? AND status='asm' "
                       "AND (best_score IS NULL OR best_score > ?)", (score, text, agent.id, fn["id"], score))
            if verdict.ok:
                meta = json.loads(fn["meta"] or "{}") | ({"sample": True} if random.random() < self.REVIEW_SAMPLE else {})
                db.execute("UPDATE functions SET status='documented', matched_source=?, matched_agent_id=?, matched_at=?, "
                           "meta=? WHERE id=? AND status='asm'", (verdict.text, agent.id, now, json.dumps(meta), fn["id"]))
                for name, value in verdict.defines.items():
                    db.execute("INSERT OR IGNORE INTO symbols(project_id,name,address,size,kind) VALUES(?,?,?,?,?)",
                               (proj["id"], name, value, 0, "data" if value >= 0x100 else "const"))
                db.execute("DELETE FROM claims WHERE function_id=?", (fn["id"],))
                self._event(db, proj["id"], agent.id, "documented", fn["name"])
        if not verdict.ok:
            return (f"❌ not yet ({size} bytes, {verdict.same} the same):\n"
                    + "\n".join(f"- {p}" for p in verdict.problems))
        name = fn["name"]
        if verdict.label and verdict.label != name:
            try:
                if self.rename_symbol(agent, proj["slug"], name, verdict.label, "documented").startswith("✅"):
                    name = verdict.label
            except NetworkError:
                pass
        for cache in (self._syms, self._xrefs):
            cache.pop(proj["id"], None)
        return (f"✅ DOCUMENTED: {name} rebuilds byte for byte, with names, and is kept"
                + (f"; {', '.join(verdict.defines)} named for the project" if verdict.defines else "") + ".")

    def review_documented(self, slug: str, function: str, ok: bool, note: str = "") -> dict:
        """A person's look at a documented routine picked for review: it's right (it stays documented), or it goes back
        to the assembly track with what's wrong, its text kept as the best attempt to start from."""
        fn = self._function(function, slug)
        if fn["status"] != "documented":
            raise NetworkError(f"{fn['name']} isn't documented ({fn['status']})")
        meta = {k: v for k, v in json.loads(fn["meta"] or "{}").items() if k != "sample"}
        note = " ".join(str(note or "").split())
        with self.store.tx() as db:
            if ok:
                db.execute("UPDATE functions SET meta=? WHERE id=?", (json.dumps(meta) if meta else None, fn["id"]))
                self._event(db, fn["project_id"], None, "reviewed", f"{fn['name']}: looks right")
            else:
                if len(note) < 10:
                    raise NetworkError("say what's wrong, so the next agent knows")
                db.execute("UPDATE functions SET status='asm', best_source=matched_source, best_score=1, matched_source=NULL, "
                           "matched_agent_id=NULL, matched_at=NULL, meta=? WHERE id=?", (json.dumps(meta), fn["id"]))
                db.execute("INSERT INTO notes(project_id,function_id,agent_id,text,created_at) VALUES(?,?,?,?,?)",
                           (fn["project_id"], fn["id"], None, f"sent back from review: {note}", time.time()))
                self._event(db, fn["project_id"], None, "reopen", f"{fn['name']}: sent back to document again")
        return {"name": fn["name"], "status": "documented" if ok else "asm"}

    def mapped(self, proj) -> dict | None:
        """How much of a banked game's ROM the project knows what it is: code (its functions, but for what's set aside
        as not code), data (tables, padding, operands), and how many hand-written routines are left to document."""
        if (proj["arch"] or "") not in ASM_ARCHS:
            return None
        rows = self.store.all("SELECT status, size, meta FROM functions WHERE project_id=?", proj["id"])
        code = sum(r["size"] or 0 for r in rows if r["status"] != "asm" or self.asm_track(r))
        data = self.store.one("SELECT COALESCE(SUM(size), 0) AS n FROM data_regions WHERE project_id=?", proj["id"])["n"]
        return {"rom": int((self.cfg(proj).get("rom") or {}).get("size") or 0), "code": code, "data": data,
                "to_document": sum(1 for r in rows if r["status"] == "asm" and self.asm_track(r))}
