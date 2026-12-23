"""Last-mile check on the native vLLM payload. Never drop evidence or shorten output budgets."""

import hashlib
import json
import re
from contextvars import ContextVar

CURRENT_BUDGET = ContextVar("collusion_payload_budget", default=None)
CURRENT_PAYLOAD = ContextVar("collusion_request_digest", default=None)


def over_limit(error):
    text = str(error).lower()
    return any(s in text for s in ("maximum context length", "context_length_exceeded", "context length exceeded", "context window exceeded", "too many input tokens"))


def _digest(payload):
    fields = {k: payload.get(k) for k in ("model", "messages", "tools", "response_format", "tool_choice", "max_tokens", "max_completion_tokens")}
    raw = json.dumps(fields, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode()).hexdigest(), raw


class PayloadBudget:
    """Per audit, shared across roles. Estimates advise; provider rejections are authoritative."""

    def __init__(self, trace=None, limit=262144):
        self.trace = trace
        self.limit = limit
        self.rejected = set()
        self.pressure_events = 0

    def check(self, payload):
        signature, raw = _digest(payload)
        if signature in self.rejected:
            raise ValueError("context_length_exceeded: identical request already rejected; narrow retrieval or use a different evidence window")
        # Do not bill image bytes as text or silently clip a valid request based on an estimate.
        text = re.sub(r"data:image/[^;]+;base64,[A-Za-z0-9+/=]+", "<image>", raw)
        ascii_chars = sum(len(s) for s in re.findall(r"[\x00-\x7f]+", text))
        estimate = len(text) - ascii_chars + (ascii_chars + 2) // 3
        reserve = payload.get("max_completion_tokens") or payload.get("max_tokens") or 0
        if estimate + reserve >= self.limit * 0.85:
            self.pressure_events += 1
        if self.trace:
            self.trace.event("collusion.payload_budget", estimated_text_tokens=estimate, output_reserve=reserve, images=text.count("<image>"), limit=self.limit, estimate_only=True, near_limit=estimate + reserve >= self.limit * 0.85)
        return signature

    def reject(self, payload, error):
        if over_limit(error):
            self.rejected.add(payload if isinstance(payload, str) else _digest(payload)[0])


def observe_error(error):
    budget = CURRENT_BUDGET.get()
    signature = CURRENT_PAYLOAD.get()
    if budget and signature:
        budget.reject(signature, error)
