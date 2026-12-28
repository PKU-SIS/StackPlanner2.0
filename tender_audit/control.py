"""Case-scoped cost counters. Novelty never certifies a business conclusion."""

import threading
from contextvars import ContextVar

RETRIEVAL_GENERATION = ContextVar("tender_retrieval_generation", default=None)


READ_SCOPE = ContextVar("tender_read_scope", default=None)


class EvidenceReads:
    """Only omitted sources are readable, once per delegation including parallel calls."""

    def __init__(self, omitted=()):
        self.omitted = frozenset(omitted)
        self.read = set()
        self.lock = threading.Lock()
        self.rejected_rounds = set()

    def available(self):
        with self.lock:
            return bool(self.omitted - self.read) and len(self.rejected_rounds) < 2

    def claim(self, source_id, generation):
        with self.lock:
            if source_id not in self.omitted:
                reason = "already_inlined"
            elif source_id in self.read:
                reason = "already_read"
            else:
                self.read.add(source_id)
                return None
            self.rejected_rounds.add(generation)
            return reason


class ModelGenerationLimit(RuntimeError):
    """No provider call is made after the case-local Researcher limit."""


class ResearchControl:
    def __init__(self, soft_limit=8, hard_limit=16, max_model_generations=24):
        if not 0 < soft_limit <= hard_limit or max_model_generations < 2:
            raise ValueError("Invalid retrieval limits")
        self.max_model_generations = max_model_generations
        self.soft_limit, self.hard_limit = (
            soft_limit,
            hard_limit,
        )
        self.low_yield_at = None
        self.calls = 0
        self.failed_queries = set()
        self.reuse = {}
        self.action_start = 0
        self.last_action_id = None
        self.generations = {}
        self.gap_rounds = {}
        self.gap_sources = {}
        self.lock = threading.RLock()

    def begin_generation(self, action_id):
        with self.lock:
            if len(self.generations) >= self.max_model_generations:
                raise ModelGenerationLimit(
                    "Researcher model-request budget exhausted; no additional model call or retrieval is allowed"
                )
            if action_id != self.last_action_id:
                self.last_action_id = action_id
                self.action_start = len(self.generations)
            key = f"{action_id}:{len(self.generations) + 1}"
            self.generations[key] = {
                "calls": 0,
                "completed": 0,
                "raw_hits": 0,
                "new_sources": 0,
                "final_model_generation": len(self.generations) + 1
                == self.max_model_generations,
            }
            return key

    def record_reuse(self, generation):
        with self.lock:
            if generation in self.generations:
                self.reuse[generation] = self.reuse.get(generation, 0) + 1

    def reserve(self, generation, gap=None):
        with self.lock:
            row = self.generations[generation]
            if self.calls >= self.hard_limit or row["final_model_generation"]:
                return {
                    "status": "retrieval_budget_exhausted",
                    "calls_used": self.calls,
                    "hard_limit": self.hard_limit,
                    "message": "不再发出此请求。使用已有完整证据结束研究；缺少关键证据须如实披露，预算耗尽不能推出通过。",
                }
            if gap is not None:
                gap = gap.strip()
                rounds = self.gap_rounds.setdefault(gap, [])
                if rounds and rounds[0] != generation:
                    if len(rounds) >= 2:
                        self.record_reuse(generation)
                        return {
                            "status": "gap_followup_used",
                            "gap": gap,
                            "source_ids": list(self.gap_sources.get(gap, {})),
                            "message": "此缺口已定向补查。根据现有证据交接，仍缺失则披露；独立规则维度可以继续查。",
                        }
                    rounds.append(generation)
                elif not rounds:
                    rounds.append(generation)
            self.calls += 1
            row["calls"] += 1
            return None

    def complete(self, generation, novelty, *, gap=None, source_ids=()):
        with self.lock:
            row = self.generations[generation]
            if gap:
                self.gap_sources.setdefault(gap, {}).update(dict.fromkeys(source_ids))
            row["completed"] += 1
            for key in ("raw_hits", "new_sources"):
                row[key] += novelty.get(key, 0)

    def record_search(self, query, success):
        with self.lock:
            if success:
                self.failed_queries.discard(query)
            else:
                self.failed_queries.add(query)

    def guidance(self):
        with self.lock:
            # Skip the in-progress generation at request projection. Only count
            # consecutive duplicate-only rounds in this specific delegation.
            rounds = [
                not row["calls"]
                for k, row in list(self.generations.items())[self.action_start :]
                if row["calls"] or k in self.reuse
            ]
            finished = [
                v
                for v in self.generations.values()
                if v["calls"] and v["calls"] == v["completed"]
            ]
            last = finished[-2:]
            low = len(last) == 2 and all(
                r["new_sources"] == 0
                or (r["raw_hits"] and 1 - r["new_sources"] / r["raw_hits"] >= 0.85)
                for r in last
            )
            if not low:
                self.low_yield_at = None
            if low and self.low_yield_at is None:
                self.low_yield_at = len(finished)
            followup_done = (
                self.low_yield_at is not None and len(finished) > self.low_yield_at
            )
            return {
                "close_after_followup": bool(
                    (followup_done and low)
                    or rounds[-2:] == [True, True]
                    or (
                        self.calls >= self.soft_limit
                        and rounds[-1:] == [True]
                        and len(last) == 2
                    )
                )
                and not self.failed_queries,
                "gaps": {key: len(rounds) for key, rounds in self.gap_rounds.items()},
                "calls_used": self.calls,
                "soft_limit": self.soft_limit,
                "hard_limit": self.hard_limit,
                "remaining": self.hard_limit - self.calls,
                "model_generations_started": len(self.generations),
                "max_model_generations": self.max_model_generations,
                "final_model_generation": len(self.generations)
                == self.max_model_generations,
                "soft_limit_reached": self.calls >= self.soft_limit,
                "low_yield": low,
                "last_rounds": [dict(r) for r in last],
            }
