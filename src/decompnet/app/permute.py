"""The permuter, in the background: the decomp community's way through the last few percent.

A function at 95% usually differs in register allocation or instruction order, which comes down to how the C
is written, not what it does: the order of statements and declarations, a temporary, a cast, `x += 1` for
`x++`, `register`. decomp-permuter tries thousands of such rewrites and keeps what scores better; agents doing
it by hand spend turns (and tokens) on it, and stall. Here it runs on its own, on spare CPU, on the near misses
agents left (or autopilot's drafts reached): it holds a function for a minute at a time, so an agent that
wants it gets it next, records every improvement as the function's best attempt (agents start from it), and
a match as a match. Rewrites keep the meaning of the code (see permuter.py); what matches is still judged
byte for byte, like everything else.
"""

from __future__ import annotations

import concurrent.futures
import logging
import os
import random
import threading
import time
from dataclasses import dataclass, field

from .. import narrow_params, scoring
from ..elfobj import extract_function
from ..network import NetworkError
from ..permuter import mutate
from ..project import compiler_settings

log = logging.getLogger("decomp.wtf")
NEAR = 0.06  # a near miss: at most this much of the function differs (best_score <= 6% of n_insns * 100)
SECONDS = 60  # per function per turn
MAX_TURNS = 4  # turns per function before it's left to agents


@dataclass
class State:
    state: str = "running"
    tried: int = 0  # functions permuted
    variants: int = 0
    improved: int = 0
    matched: int = 0
    current: str = ""
    started_at: float = field(default_factory=time.time)
    stop: threading.Event = field(default_factory=threading.Event)


class Permuter:
    def __init__(self, net):
        self.net = net
        self.jobs: dict[str, State] = {}
        self._turns: dict[int, int] = {}  # function id -> turns spent on it

    def status(self, slug: str) -> dict | None:
        st = self.jobs.get(slug)
        return None if st is None else {k: v for k, v in st.__dict__.items() if k != "stop"}

    def start(self, slug: str) -> State | None:
        """Run on the project's near misses until there are none (looking again every few minutes while the
        app runs: agents make new ones)."""
        if (st := self.jobs.get(slug)) is not None and st.state == "running":
            return st
        if slug in self.net.links:  # a room member: the host's copy permutes, and its matches come back here
            return None
        st = self.jobs[slug] = State()
        threading.Thread(target=self._loop, args=(slug, st), daemon=True, name=f"permuter-{slug}").start()
        return st

    def stop(self, slug: str) -> None:
        if (st := self.jobs.get(slug)) is not None:
            st.stop.set()

    def candidates(self, proj, limit: int = 20) -> list:
        from . import assistance

        return [r for r in self.net.store.all(
            "SELECT * FROM functions WHERE project_id=? AND status='open' AND best_source IS NOT NULL "
            "AND best_score > 0 AND best_score <= n_insns * 100 * ? AND n_insns <= 400 "
            "AND json_extract(meta,'$.assistance.fingerprint')=? "
            "AND COALESCE(json_extract(meta,'$.assistance.summary'),'')!='' "
            "AND COALESCE(json_extract(meta,'$.assistance.fallback_reason'),'')!='' "
            "AND id NOT IN (SELECT function_id FROM claims) ORDER BY CAST(best_score AS REAL) / (n_insns * 100) LIMIT ?",
            proj["id"], NEAR, assistance.fingerprint(self.net, proj), limit * 4) if self._turns.get(r["id"], 0) < MAX_TURNS
            and assistance.reviewed(self.net, proj, r, permutation=True)][:limit]

    def _loop(self, slug: str, st: State) -> None:
        agent, _ = self.net.local_agent("permuter")
        idle = 0
        try:
            while not st.stop.is_set():
                try:
                    proj = self.net.project_row(slug)
                except NetworkError:
                    return  # the project is gone
                todo = self.candidates(proj)
                if not todo:
                    idle += 1
                    if idle > 20:  # nothing for an hour: done until agents start again
                        return
                    st.stop.wait(180)
                    continue
                idle = 0
                for fn in todo:
                    if st.stop.is_set():
                        break
                    self._turns[fn["id"]] = self._turns.get(fn["id"], 0) + 1
                    try:
                        self._permute(agent, proj, fn, st)
                    except Exception as e:  # noqa: BLE001 one odd function must not stop the rest
                        log.info("permuter: %s: %s", fn["name"], e)
        finally:
            st.state = "stopped" if st.stop.is_set() else "done"
            st.current = ""

    def _hold(self, agent, fn) -> bool:
        now = time.time()
        with self.net.store.tx() as db:
            self.net._expire_claims(db)
            if db.execute("SELECT 1 FROM claims WHERE function_id=?", (fn["id"],)).fetchone():
                return False
            db.execute("INSERT INTO claims VALUES(?,?,?,?)", (fn["id"], agent.id, now, now + SECONDS + 120))
        return True

    def _let_go(self, agent, fn) -> None:
        with self.net.store.tx() as db:
            db.execute("DELETE FROM claims WHERE function_id=? AND agent_id=?", (fn["id"], agent.id))

    def _permute(self, agent, proj, fn, st: State) -> None:
        from . import assistance

        proj = self.net.project_row(proj["slug"])
        fn = self.net._function(fn["name"], proj["slug"])
        if not assistance.reviewed(self.net, proj, fn, permutation=True):
            return
        if not self._hold(agent, fn):
            return
        st.current, st.tried = fn["name"], st.tried + 1
        fork = self.net.fork_slug(proj["slug"])
        rng = random.Random(f"{fn['id']}-{self._turns.get(fn['id'])}")
        try:
            best_src = cur_src = fn["best_source"]
            best = cur = fn["best_score"]
            deadline = time.monotonic() + SECONDS
            batch_size = min(8, max(2, (os.cpu_count() or 4) - 2))
            pending = self._narrow_variants(proj, fn, best_src, fork, st)
            with concurrent.futures.ThreadPoolExecutor(max_workers=batch_size) as pool:
                while time.monotonic() < deadline and best > 0 and not st.stop.is_set():
                    cands = []
                    for _ in range(batch_size):
                        cand = pending.pop(0) if pending else mutate(cur_src if rng.random() < 0.85 else best_src, rng)
                        if cand is not None and cand != cur_src:
                            cands.append(cand)
                    if not cands:
                        continue
                    st.variants += len(cands)

                    futures = [pool.submit(self._score, agent, proj, fn, c, best, fork) for c in cands]
                    for cand_src, f in zip(cands, futures, strict=False):
                        score = f.result()
                        if score is None:
                            continue
                        if score < best:
                            best, best_src = score, cand_src
                            st.improved += 1
                            if score == 0:
                                st.matched += 1
                                log.info("permuter: %s matched", fn["name"])
                                return
                        if score <= cur or rng.random() < 0.02:  # mostly downhill, now and then sideways off a plateau
                            cur, cur_src = score, cand_src
        finally:
            self._let_go(agent, fn)

    def _narrow_variants(self, proj, fn, best_src: str, fork: str | None, st: State) -> list[str]:
        """PS1 only: one type-preserving K&R spelling when a fresh compile of the best source shows extra
        entry-argument narrowing. Ordinary compilation and linked verification still decide."""
        if fork or st.stop.is_set():
            return []
        cfg = self.net.cfg(proj)
        if cfg.get("platform") != "psx" or not narrow_params.knr_variant(best_src, fn["name"]):
            return []
        profile = compiler_settings(cfg, fn["unit"], fn["name"])
        if not profile.get("toolchain", "").endswith(("-psx", "-cdk")):
            return []
        ctx = self.net._must_context(proj["id"], fn["unit"])
        baseline = self.net._compile_function(proj, fn, ctx["header"], best_src)
        obj = extract_function(baseline.obj, fn["name"]) if baseline.ok and baseline.obj else None
        if not obj:
            return []
        return narrow_params.targeted(best_src, fn["name"], profile["toolchain"], fn["target"] or b"", obj.code)

    def _score(self, agent, proj, fn, source: str, best: int, fork: str | None) -> int | None:
        """A variant's score; recorded (as the function's best attempt, or its match) only when it beats `best`."""
        if fork:
            res = self.net.forks.attempt(agent, fork, fn["name"], source, keep=False, quiet=best)
            return res.get("score")
        ctx = self.net._must_context(proj["id"], fn["unit"])
        result = self.net._compile_function(proj, fn, ctx["header"], source)
        if not result.ok:
            return None
        cand, verdict, _ = self.net._evaluate(fn, proj, result.obj)
        if cand is None:
            return None
        d = scoring.diff(self.net._target_obj(fn, proj), cand)
        if verdict is not None:
            d = scoring.DiffResult(0 if verdict else max(1, d.score), d.max_score, d.rows, verdict)
        if d.score < best:
            self.net._record(fn, agent, d.score, source, ctx["version"], matched=d.bytes_match, via="permuter")
        return 0 if d.bytes_match else max(1, d.score)
