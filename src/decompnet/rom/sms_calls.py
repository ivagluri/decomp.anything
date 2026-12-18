"""Bounded evaluation of ordinary callees using actual incoming register and bus facts.

Every return path contributes to the caller's continuation. Unknown sources, unsupported return
traffic and exhausted evaluation remain unresolved. The stack is virtual: physical SP/device aliases
and asynchronous interrupts need separate qualification. This is static interpretation, not a CPU core.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import sms_effects, sms_registers, sms_stack, sms_trace_writes, z80
from .sms_analysis import Budget
from .sms_decode import decode
from .sms_mapping import BusState, Mapper, join
from .sms_paths import Limits, Paths
from .sms_stack import StackWord as StackWord
from .sms_state import State

INLINE_LIMIT = 32  # the most bytes after a call a callee may be found to read and return past



@dataclass
class Result:
    returns: list[State] = field(default_factory=list)
    reasons: set[str] = field(default_factory=set)
    entries: list[tuple[int, int, BusState]] = field(default_factory=list)
    inline: int = 0  # every return path came back this many bytes past the call: operands the callee read

    def resume(self, caller: State, *, conditional: bool = False) -> State | None:
        if self.reasons:
            out = caller.copy()
            out.mapping, out.mem, out.stack = BusState(), {}, []
            out.sp = out.stack_top = None
        else:
            states = self.returns + ([caller] if conditional else [])
            if not states:
                return None
            out = caller.copy()
            out.mapping = join(state.mapping for state in states)
            out.mem = {key: value for key, value in states[0].mem.items()
                       if all(state.mem.get(key) == value for state in states[1:])}
            for name in ("sp", "stack_top"):
                values = {getattr(state, name) for state in states}
                setattr(out, name, next(iter(values)) if len(values) == 1 else None)
        out.a = out.hl = out.de = out.bc = out.c = None
        out.cmp = out.low = out.bound = out.index = out.base = None
        return out


class Evaluator:
    def __init__(self, data: bytes, model: Mapper, *, hints=None, in_data=lambda _flat: False,
                 limits: Limits | None = None, depth: int = 8, budget: Budget | None = None):
        if type(depth) is not int or not 1 <= depth <= 64:
            raise ValueError("call depth must be between 1 and 64")
        self.data, self.model = data, model
        self.hints, self.in_data = hints or {}, in_data
        self.game_gear = self.hints.get("platform") == "gg"
        self.limits, self.depth = limits or Limits(steps=2048), depth
        self.budget = budget
        self.cache: dict[tuple, Result] = {}  # complete evaluations by call and incoming facts (read, never changed)

    def evaluate(self, target: int, caller: State, return_cpu: int, *, skip: int = 0,
                 already_pushed: bool = False) -> Result:
        # The same call from the same facts evaluates the same way, so later rounds and paths reuse it; an
        # evaluation the shared analysis budget cut short is not kept.
        key = (target, return_cpu, skip, already_pushed, caller.mapping, caller.a, caller.hl, caller.de, caller.bc,
               caller.c, frozenset(caller.mem.items()), caller.sp, caller.stack_top)
        if (known := self.cache.get(key)) is not None:
            return known
        before = (self.budget.stopped, len(self.budget.exhausted)) if self.budget is not None else None
        result = self._frame(target, caller, return_cpu, skip, 0, [self.limits.steps], already_pushed)
        if before is None or self.budget is None or (self.budget.stopped, len(self.budget.exhausted)) == before:
            self.cache[key] = result
        return result

    def _frame(self, target, caller, return_cpu, skip, depth, fuel, already_pushed=False):
        result = Result()
        st = State(caller.mapping, caller.a, caller.hl, caller.de, caller.bc,
                   dict(caller.mem), [StackWord("return", return_cpu)], sp=caller.sp, stack_top=caller.stack_top)
        st.c = caller.c
        reason = sms_stack.pop(st, self.model, apply=False) if already_pushed else sms_stack.push(st, self.model)
        if reason:
            result.reasons.add(reason)
            return result
        if (flat := self.model.resolve(target, caller.mapping).rom_offset) is not None and not self.in_data(flat):
            result.entries.append((flat, target, caller.mapping))
            if self.budget is not None and not self.budget.enter(flat, target):
                result.reasons.update(self.budget.exhausted)
                return result
        if depth >= self.depth:
            result.reasons.add("call depth budget exhausted")
            return result
        work, paths = [(target, st)], Paths(self.limits)
        expected = (return_cpu + skip) & 65535
        shifted: list[tuple[int, State]] = []  # returns past the call (undeclared operands), by how far
        while work:
            cpu, st = work.pop()
            while True:
                flat = self.model.resolve(cpu, st.mapping).rom_offset
                if flat is None or self.in_data(flat):
                    result.reasons.add("callee instruction source is unresolved or declared data")
                    break
                if not paths.admit(flat, cpu, st):
                    break
                if fuel[0] <= 0:
                    result.reasons.add("call instruction budget exhausted")
                    break
                if self.budget is not None and not self.budget.step(call=True):
                    result.reasons.update(self.budget.exhausted)
                    break
                fuel[0] -= 1
                text, length = decode(self.data, flat, cpu)
                if text.startswith("db "):
                    result.reasons.add("callee instruction is undecoded")
                    break
                if reason := sms_effects.interrupt_limit(text):
                    result.reasons.add(reason)
                    break
                st.n += 1
                next_cpu = (cpu + length) & 65535
                kind, to = z80.flow(text)
                if text.startswith("jp ("):
                    kind, to = "jump", st.hl if text == "jp (hl)" else None
                writes = sms_effects.memory_writes(text, {"a": st.a, "hl": st.hl, "de": st.de, "bc": st.bc})
                source_change = sms_effects.port_may_change_source(text, st.port, game_gear=self.game_gear)
                if reasons := sms_trace_writes.limits(writes, self.model):
                    result.reasons.update(reasons)
                    break
                if any(write.cpu is None for write in writes) or source_change:
                    result.reasons.add("callee has unqualified memory or source-control writes")
                    break
                if reason := sms_stack.write_alias(st, writes):
                    result.reasons.add(reason)
                    break
                if text.startswith("ld sp, ") or text in ("inc sp", "dec sp"):
                    result.reasons.add("callee changes physical stack placement")
                    break
                sms_trace_writes.apply(st, writes, source_change, self.model)
                if text.startswith("push "):
                    if reason := sms_stack.push(st, self.model):
                        result.reasons.add(reason)
                        break
                    reg = text[5:]
                    st.stack.append(StackWord(reg, st.a if reg == "af" else getattr(st, reg, None)))
                    st.pushed = True
                elif text.startswith("pop "):
                    if not st.stack:
                        result.reasons.add("callee reads beyond its virtual return stack")
                        break
                    if reason := sms_stack.pop(st, self.model):
                        result.reasons.add(reason)
                        break
                    saved, reg = st.stack.pop(), text[4:]
                    value = saved.value
                    if reg == "af" and saved.kind != "af":
                        value = value >> 8 if type(value) is int else None
                    elif reg != "af" and saved.kind == "af":
                        value = None  # flags were not tracked as the low byte
                    if reg in ("af", "hl", "de", "bc"):
                        setattr(st, "a" if reg == "af" else reg, value)
                elif kind in ("ret", "cret"):
                    returned = st.copy()
                    if reason := sms_stack.pop(returned, self.model):
                        result.reasons.add(reason)
                        if kind == "ret":
                            break
                        cpu = next_cpu
                        continue
                    if not returned.stack or returned.stack[-1].kind == "af":
                        result.reasons.add("callee return destination is unqualified")
                    else:
                        destination = returned.stack.pop().value
                        if destination == expected and not returned.stack:
                            result.returns.append(returned)
                        elif type(destination) is int and returned.stack:
                            work.append((destination, returned))  # a pushed computed continuation
                        elif not skip and not already_pushed and type(destination) is int and \
                                0 < (destination - return_cpu) & 65535 <= INLINE_LIMIT and not returned.stack:
                            shifted.append(((destination - return_cpu) & 65535, returned))
                        else:
                            result.reasons.add("callee changes or loses the return continuation")
                    if kind == "ret":
                        break
                elif kind == "call" and to is not None:
                    callee = self.model.resolve(to, st.mapping).rom_offset
                    conditional = "," in text
                    inline = (self.hints.get("inline") or {}).get(callee, 0)
                    if inline and conditional:
                        result.reasons.add("conditional inline continuation is unqualified")
                        break
                    nested = Result(entries=[(callee, to, st.mapping)]) if callee is not None and \
                        callee in self.hints.get("noreturn", ()) else \
                        self._frame(to, st, next_cpu, inline, depth + 1, fuel)
                    if nested.inline and conditional:
                        nested = Result(nested.returns, nested.reasons | {"conditional inline continuation is unqualified"},
                                        nested.entries, nested.inline)
                    result.reasons.update(nested.reasons)
                    result.entries.extend(nested.entries)
                    st = nested.resume(st, conditional=conditional)
                    if st is None or nested.reasons:
                        break
                    next_cpu = (next_cpu + inline + nested.inline) & 65535
                else:
                    sms_registers.apply(st, text, self.model)
                if kind in ("jump", "cjump"):
                    if to is None and text == "jp (hl)":
                        to = st.hl
                    if to is None:
                        result.reasons.add("callee jump destination is unresolved")
                    else:
                        work.append((to, st.copy()))
                    if kind == "jump":
                        break
                cpu = next_cpu
        result.reasons.update("call instruction budget exhausted" if reason == "instruction budget exhausted" else reason
                              for reason in paths.exhausted)
        if shifted:
            # Undeclared operands only when every path agrees on them and nothing else is unresolved.
            if len({k for k, _ in shifted}) == 1 and not result.returns and not result.reasons:
                result.inline, result.returns = shifted[0][0], [state for _, state in shifted]
            else:
                result.reasons.add("callee changes or loses the return continuation")
        return result
