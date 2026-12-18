"""Master System / Game Gear cartridge profiles: a project's declared mapping and build intent, and the gate that
refuses source until the mapping is supported (ported from SynapticDreams c5d3dd39)."""
from __future__ import annotations

import json
import time
from pathlib import Path

from ..network import NetworkError
from ..rom import sms_identity, sms_locations, sms_mapper_evidence, sms_profile
from ..rom.sms_mapping import Mapper
from . import sms_profile_proposal as proposal


class SMSProjects:
    def __init__(self, net):
        self.net = net

    def require(self, project=None, function=None, *, row=None):
        net = self.net
        proj = net.store.one("SELECT * FROM projects WHERE id=?", row["id"]) if row is not None else \
            net._project(project) if project or not function else net.store.one(
            "SELECT * FROM projects WHERE id=?", net._function(function, None)["project_id"])
        if proj is None:
            raise NetworkError("the project is no longer available")
        cfg = net.cfg(proj)
        try:
            sms_profile.require_supported(cfg)
        except ValueError as exc:
            raise NetworkError(str(exc)) from None
        if cfg.get("kind") == "rom" and (cfg.get("arch") or proj["arch"] or "").lower() == "z80" and \
                sms_profile.read(cfg)["mapper"] == "mapperless" and net.store.one(
                    "SELECT 1 FROM functions WHERE project_id=? AND rom_offset IS NOT NULL "
                    "AND (vram IS NULL OR vram!=rom_offset) LIMIT 1", proj["id"]):
            raise NetworkError("mapperless mapping differs from the current function coordinates; preview and apply a resplit first")

    def inspect(self, slug):
        proj = self.net._project(slug)
        cfg = self.net.cfg(proj)
        view = sms_profile.describe(cfg)
        if view is None or cfg.get("kind") != "rom":
            raise NetworkError("cartridge profiles are for SMS/GG ROM projects")
        try:
            image = sms_identity.strip_copier_header((Path(proj["root"]) / cfg["rom"]["file"]).read_bytes())
            sms_identity.verify_normalized(image, cfg["rom"].get("identity"), cfg["rom"].get("sha1"))
            suggestions = sms_mapper_evidence.inspect(image)
        except (OSError, ValueError):
            suggestions = {"available": False, "message": "Mapper evidence unavailable: original input is missing or differs."}
        return {**view, "mappers": list(sms_profile.MAPPERS), "variants": list(sms_profile.VARIANTS),
                "suggestions": suggestions}

    def model(self, proj):
        cfg = self.net.cfg(proj)
        try:
            return Mapper(sms_profile.listing_mapper(cfg), int(cfg["rom"].get("size") or 0))
        except ValueError as exc:
            raise NetworkError(f"cartridge model is unavailable for analysis: {exc}") from None

    def place(self, proj, at, function=None):
        """Resolve an annotation location without choosing a bank from a unique CPU-name coincidence."""
        net, text = self.net, str(at or "").strip()
        try:
            model = self.model(proj)
            row = net.store.one("SELECT rom_offset, vram FROM functions WHERE project_id=? AND name=?", proj["id"], text)
            if row is not None and row["rom_offset"] is not None and row["vram"] is not None:
                return sms_locations.coordinate(model, row["rom_offset"], row["vram"])
            context = None
            if function:
                row = net._function(function, proj["slug"])
                if row["rom_offset"] is not None and row["vram"] is not None:
                    context = row["rom_offset"], row["vram"]
            return sms_locations.resolve(model, text, context)
        except ValueError as exc:
            raise NetworkError(str(exc)) from None

    def brief(self, proj):
        view = sms_profile.describe(self.net.cfg(proj))
        assert view is not None  # only SMS/GG projects reach this manager
        profile = view["profile"] or {}
        return [f"Cartridge mapping: {profile.get('mapper', 'unknown')} ({view['status']}); "
                f"build intent: {profile.get('variant', 'unknown')}.", view["message"]]

    @staticmethod
    def _preserve_sources(db, pid, old, new):
        if old["mapper"] != new["mapper"] and new["mapper"] not in ("unknown", "unsupported") and db.execute(
                "SELECT 1 FROM functions WHERE project_id=? AND status IN ('matched','documented')", (pid,)).fetchone():
            raise NetworkError("changing mapping with accepted source requires revalidation; existing work is retained")

    @staticmethod
    def _bind_legacy_identity(db, pid, cfg, image):
        functions = db.execute('SELECT rom_offset,target FROM functions WHERE project_id=?', (pid,)).fetchall()
        proposal.bind_identity(cfg, image, functions)

    def follow_host(self, slug, profile):
        """Apply a declaration from the authenticated room state only for this exact local revision."""
        net = self.net
        if slug not in net.links:
            raise NetworkError("host profile updates require a linked room")
        proj = net._project(slug)
        with net.store.tx() as db:
            cfg = json.loads(db.execute("SELECT config FROM projects WHERE id=?", (proj["id"],)).fetchone()["config"])
            if cfg.get("platform") not in ("sms", "gg"):
                raise NetworkError("host cartridge profiles are for SMS/GG projects")
            try:
                old = sms_profile.read(cfg)
                if cfg["rom"].get("identity") is None:
                    image = sms_identity.strip_copier_header((Path(proj["root"]) / cfg["rom"]["file"]).read_bytes())
                    sms_identity.verify_normalized(image, None, cfg["rom"].get("sha1"))
                    self._bind_legacy_identity(db, proj["id"], cfg, image)
                incoming = sms_profile.read({**cfg, "sms_profile": profile})
            except (ValueError, TypeError) as exc:
                raise NetworkError(str(exc)) from None
            if incoming == old:
                return
            self._preserve_sources(db, proj["id"], old, incoming)
            cfg["sms_profile"] = incoming
            cfg.pop("export", None)
            db.execute("UPDATE projects SET config=? WHERE id=?", (json.dumps(cfg), proj["id"]))
        getattr(net, "_progress_cache", {}).pop(proj["id"], None)  # (the SMS progress view: not ported yet)

    def configure(self, slug: str, mapper: str, variant: str, reason: str) -> dict:
        net = self.net
        proj = net._project(slug)
        if slug in net.links or net.cfg(proj).get("link"):
            raise NetworkError("the room host selects cartridge mapping")
        self.inspect(slug)
        cfg = net.cfg(proj)
        image = sms_identity.strip_copier_header((Path(proj["root"]) / cfg["rom"]["file"]).read_bytes())
        try:
            sms_identity.verify_normalized(image, cfg["rom"].get("identity"), cfg["rom"].get("sha1"))
        except ValueError as exc:
            raise NetworkError(str(exc)) from None
        ap = net.autopilots.get(slug)
        job = net.twins.jobs.get(slug)
        if (ap and ap.get("state") == "running") or (net.permuter.status(slug) or {}).get("state") == "running" or \
                (job and job.state == "running") or proj["id"] in net.twins._busy:
            raise NetworkError("stop this project's background analysis before changing its profile")
        with net.store.tx() as db:
            current = json.loads(db.execute("SELECT config FROM projects WHERE id=?", (proj["id"],)).fetchone()["config"])
            if current["rom"] != cfg["rom"]:
                raise NetworkError("ROM metadata changed while selecting its profile; retry with the current revision")
            if db.execute("SELECT 1 FROM claims c JOIN functions f ON f.id=c.function_id WHERE f.project_id=? "
                          "AND c.expires_at>?", (proj["id"], time.time())).fetchone():
                raise NetworkError("release this project's claims before changing its profile")
            try:
                old = sms_profile.read(current)
            except (ValueError, TypeError) as exc:
                raise NetworkError(str(exc)) from None
            functions = db.execute('SELECT rom_offset,target FROM functions WHERE project_id=?', (proj['id'],)).fetchall()
            candidate = proposal.prepare(current, image, mapper, variant, reason, functions)
            profile = candidate['sms_profile']
            # A profile edit cannot reinterpret previously accepted source without a resplit/revalidation workflow.
            self._preserve_sources(db, proj["id"], old, profile)
            db.execute("UPDATE projects SET config=? WHERE id=?", (json.dumps(candidate), proj["id"]))
            net._event(db, proj["id"], None, "profile", f"SMS/GG mapping {mapper}; build intent {variant}: {profile['reason']}")
        getattr(net, "_progress_cache", {}).pop(proj["id"], None)  # (the SMS progress view: not ported yet)
        return self.inspect(slug)
