"""Allowlisted, bounded accounting. Message usage is per request; result usage is per turn."""

import math
import re
import time

FIELDS = {
    "input": "input_tokens",
    "output": "output_tokens",
    "cacheRead": "cache_read_input_tokens",
    "cacheWrite": "cache_creation_input_tokens",
}
MODEL = re.compile(r"[A-Za-z0-9_./:@-]{1,100}")


def number(n, *, money=False):
    if type(n) is int and 0 <= n <= 10**15:
        return n
    if money and type(n) is float and math.isfinite(n) and 0 <= n <= 10**12:
        return n
    return None


def counts(usage):
    if not isinstance(usage, dict):
        return {}
    return {k: usage[v] for k, v in FIELDS.items() if number(usage.get(v)) is not None}


def totals(models, cost, unknown=False):
    out = {}
    if (
        isinstance(models, dict)
        and models
        and len(models) <= 128
        and all(isinstance(v, dict) for v in models.values())
    ):
        for k, f in [
            ("input", "inputTokens"),
            ("output", "outputTokens"),
            ("cacheRead", "cacheReadInputTokens"),
            ("cacheWrite", "cacheCreationInputTokens"),
        ]:
            vals = [number(v.get(f)) for v in models.values()]
            if all(n is not None for n in vals):
                out[k] = sum(vals)
    if not unknown and number(cost, money=True) is not None:
        out["costUsd"] = cost
    return out


class Meter:
    def __init__(self):
        self.requests = {}
        self.latest = self.streaming = None
        self.started = None
        self.elapsed = 0
        self.final = None

    def observe(self, frame):
        if frame.get("type") == "result":
            self.final = frame
            return
        if frame.get("parent_tool_use_id") or frame.get("isSidechain"):
            return
        typ = frame.get("type")
        e = frame.get("event") if typ == "stream_event" else {}
        if not isinstance(e, dict):
            return
        event = e.get("type")
        if typ == "assistant" or event == "message_start":
            msg = (frame if typ == "assistant" else e).get("message")
            if not isinstance(msg, dict):
                return
            key, model = msg.get("id"), msg.get("model")
            if (
                not isinstance(key, str)
                or not 0 < len(key) <= 200
                or not isinstance(model, str)
                or not MODEL.fullmatch(model)
            ):
                return
            if key not in self.requests and len(self.requests) >= 2048:
                return
            if key not in self.requests:
                self.latest = key
            rec = self.requests.setdefault(key, {"model": model})
            self.merge(rec, counts(msg.get("usage")))
            if event == "message_start" and self.streaming != key:
                self.streaming, self.started = key, time.monotonic()
        elif event == "message_delta" and self.streaming:
            self.merge(self.requests[self.streaming], counts(e.get("usage")))
        elif event == "message_stop" and self.started is not None:
            self.elapsed += time.monotonic() - self.started
            self.started = self.streaming = None

    @staticmethod
    def merge(target, update):
        # Some CLI versions replay a partial assistant message with initial zero counts.
        for k, v in update.items():
            target[k] = max(v, target.get(k, 0))

    def snapshot(self):
        res = self.final or {}
        out = {
            k: sum(v[k] for v in self.requests.values())
            for k in FIELDS
            if self.requests and all(k in v for v in self.requests.values())
        }
        out.update(counts(res.get("usage")))
        for name, field in [
            ("reportedApiMs", "duration_api_ms"),
            ("durationMs", "duration_ms"),
        ]:
            n = number(res.get(field), money=name == "costUsd")
            if n is not None:
                out[name] = n
        if self.final is not None:
            ledger = totals(
                res.get("modelUsage"),
                res.get("total_cost_usd"),
                res.get("hasUnknownModelCost") is True,
            )
            if ledger:
                out["reportedTotals"] = ledger
        if self.final is None and self.requests:
            elapsed = self.elapsed + (
                time.monotonic() - self.started if self.started is not None else 0
            )
            if elapsed > 0:
                out["liveMs"] = round(elapsed * 1000)
        if self.requests:
            out["steps"] = len(self.requests)
        last = self.requests.get(self.latest, {})
        if all(k in last for k in ("input", "cacheRead", "cacheWrite")):
            out["contextUsed"] = last["input"] + last["cacheRead"] + last["cacheWrite"]
            out["contextModel"] = last["model"]
            models = res.get("modelUsage")
            matched = models.get(last["model"]) if isinstance(models, dict) else None
            if isinstance(matched, dict) and number(matched.get("contextWindow")):
                out["contextWindow"] = matched["contextWindow"]
        return out
