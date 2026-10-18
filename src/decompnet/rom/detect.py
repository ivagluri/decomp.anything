"""Work out what the user picked: a console ROM (N64, GBA, Game Boy/Color), a PlayStation executable, or a PlayStation
disc image."""

from __future__ import annotations

import contextlib
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

from . import c64, chd, elfexe, gb, gba, n64, nes, overlays, pe, ps2, psx, sms
from .n64 import RomError

PLATFORMS = {"n64": "Nintendo 64", "psx": "PlayStation", "ps2": "PlayStation 2", "gba": "Game Boy Advance",
             "gb": "Game Boy", "gbc": "Game Boy Color", "nes": "Nintendo Entertainment System",
             "sms": "Sega Master System", "gg": "Sega Game Gear", "c64": "Commodore 64", "windows": "Windows",
             "linux": "Linux"}
SMALL = 64 * 1024 * 1024  # ROMs and programs are read whole; disc images are read from disk
_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _filename(name: str, fallback: str, *, keep_extension: bool = True) -> str:
    """The picked file's own name, made safe for a project folder. `game.exe` is only the fallback."""
    if not name:
        return fallback
    base = Path(str(name).replace("\\", "/")).name
    base = _INVALID.sub("_", base).strip().rstrip(".")
    if not base or base in (".", ".."):
        return fallback
    if not keep_extension:
        stem = Path(base).stem
        if stem and stem not in (".", ".."):
            base = stem + Path(fallback).suffix
    if len(base) > 200:
        suffix = Path(base).suffix
        base = base[:200 - len(suffix)] + suffix
    return base


@dataclass
class Picked:
    platform: str  # n64 | psx | ps2 | gba | gb | gbc | nes | sms | gg | windows | linux
    data: bytes  # what we split: a z64 ROM, a PS-X EXE or a PS2 ELF
    filename: str  # name to store it under in the project folder
    info: dict
    big_endian: bool
    overlays: list = field(default_factory=list)  # (name, bytes, load address): code in other files on the disc
    image: object | None = None  # PE/ELF already read by identify(): importing doesn't parse it twice
    debug_files: list = field(default_factory=list)  # sanitized basename and local debug bytes


def _program(data: bytes, name: str = "") -> Picked | None:
    if gba.is_gba(data):
        return Picked("gba", data, _filename(name, "rom.gba"), gba.read_info(data), False)
    if nes.is_nes(data):
        return Picked("nes", data, _filename(name, "rom.nes"), nes.read_info(data, name), False)
    if gb.is_gb(data):
        info = gb.read_info(data)
        ext = "gbc" if info["platform"] == "gbc" else "gb"
        return Picked(info["platform"], data, _filename(name, f"rom.{ext}"), info, False)
    if sms.is_sms(data, name):
        info = sms.read_info(data, name)
        data = sms.strip_copier_header(data)  # (a copier's 512-byte header: the project keeps the cartridge itself)
        return Picked(info["platform"], data, _filename(name, f"rom.{info['platform']}"), info, False)
    if data[:4] in n64.MAGIC:
        rom, info = n64.read_info(data)
        # read_info normalizes to a big-endian .z64, so a .v64/.n64 name would now be wrong.
        return Picked("n64", rom, _filename(name, "rom.z64", keep_extension=False), info.to_dict() | {"platform": "n64", "gp": 0}, True)
    if data[:8] == b"PS-X EXE":
        exe, info = psx.read_exe(data, name)
        return Picked("psx", exe, _filename(name, "game.exe"), info, False)
    if ps2.is_mips_elf(data):
        elf, info = ps2.read_elf(data, name)
        return Picked("ps2", elf, _filename(name, "game.elf"), info, False)
    if pe.is_pe(data):
        try:
            image = pe.read(data, name)
        except pe.PeError as e:
            raise RomError(str(e)) from e
        return Picked("windows", data, _filename(name, "game.exe"), image.info, False, image=image)
    if elfexe.is_x86_elf(data):
        try:
            image = elfexe.read(data, name)
        except elfexe.ElfError as e:
            raise RomError(str(e)) from e
        return Picked("linux", data, _filename(name, "program.elf"), image.info, False, image=image)
    return None


def identify(src: bytes | Path, name: str = "", log=None, cue_track: int | None = None) -> Picked:
    """What the user picked: a ROM or program (bytes or a file), or a disc image (read from the file in place)."""
    if cue_track is not None and (not isinstance(src, (str, Path)) or Path(src).suffix.lower() != ".cue"):
        raise RomError("cue_track applies to a local CUE sheet")
    if isinstance(src, (str, Path)):
        path = Path(src)
        name = name or path.name
        if path.suffix.lower() == ".cue":
            from . import cue

            sheet = cue.read(path)
            selected = sheet.select(cue_track)
            with cue.TrackStream(selected) as stream:
                picked = _from_disc(stream, name)
            picked.info["disc"].update({"format": "cue", "track": selected.number,
                                        "tracks": [t.metadata() for t in sheet.tracks]})
            return picked
        if path.stat().st_size <= SMALL:
            return identify(path.read_bytes(), name, log=log)
        with open(path, "rb") as f:
            head = f.read(0x1000)
        if pe.is_pe(head) or elfexe.is_x86_elf(head):  # PC programs are often larger than the in-memory ROM limit
            return identify(path.read_bytes(), name)
        head = head[:8]
        if chd.is_chd(head):  # a compressed disc image: read in place, a hunk at a time
            with chd.Chd(path) as disc:
                if psx.is_disc(disc):
                    picked = _from_disc(disc, name)
                    picked.info["disc"]["format"] = "chd"
                    return picked
            raise RomError("this CHD doesn't hold a PlayStation disc this app can read")
        with open(path, "rb") as f:
            if psx.is_disc(f):
                return _from_disc(f, name)
        raise RomError("this file is too big for a ROM and isn't a disc image this app can read")
    picked = _program(src, name)
    if picked is not None:
        return picked
    found = c64.identify(src, name, log=log)  # a Commodore 64 program, tape, disk, cartridge or snapshot
    if found is not None:
        image, info = found
        return Picked("c64", image, "memory.c64", info, False)
    if name.lower().endswith(".cue"):
        raise RomError("import a CUE sheet by its local path, with its binary tracks in the same folder")
    if psx.is_disc(src):
        return _from_disc(src, name)
    if src[:4] == b"\x7fELF":
        raise RomError("this ELF program isn't for x86/x86-64 Linux or a console decomp.wtf can split from scratch yet")
    raise RomError("this isn't a ROM, disc or game program this app can read: pick an N64 ROM (.z64, .n64, .v64), "
                   "a Game Boy or Game Boy Color ROM (.gb, .gbc), an NES ROM (.nes), a Master System or Game Gear ROM "
                   "(.sms, .gg), a Commodore 64 program (.prg, .t64, .d64, .tap, .crt, .g64) or VICE snapshot (.vsf), "
                   "a PlayStation 1 or 2 disc image (.bin, .img, .iso, .cue, .chd) or its program file (e.g. SLUS_200.00)")


def _from_disc(src, name: str = "") -> Picked:
    raw, boot, _platform = psx.from_disc(src)
    picked = _program(raw, boot)
    if picked is None:
        raise RomError(f"the disc's program {boot} isn't a PlayStation executable this app can read")
    if name:
        # The stored file is the disc's program, not the disc image: keep the disc's name, use its program extension.
        picked.filename = _filename(name, picked.filename, keep_extension=False)
    disc = psx._Disc(src)
    picked.info["disc"] = {"format": "iso" if disc.size == 2048 else "raw", "sector_size": disc.size, "skip": disc.skip}
    if picked.platform == "psx":
        from .psyqsym import discover

        with contextlib.suppress(RomError, struct.error, IndexError):
            picked.debug_files = discover(psx._Disc(src))
        main = (picked.info["load"], picked.info["load"] + picked.info["size"] - 0x800)
    else:
        segs = overlays._elf_segments(raw) or []
        main = (min((a for a, _ in segs), default=0), max((a + len(d) for a, d in segs), default=0))
    try:
        discovery = {}
        picked.overlays = overlays.find(psx._Disc(src), boot, picked.platform, main, discovery)
        picked.info["overlay_discovery"] = discovery
    except (RomError, struct.error, IndexError):  # an odd disc: the program alone still works
        picked.overlays = []
    return picked
