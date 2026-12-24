"""Claude backend for the optional LLM layer, through the official ``anthropic`` SDK (``pip install anthropic``).

The package is only needed when ``SWARM_LLM_MODEL`` names a Claude model; without it the desk says so and runs on its rules. The reply
format is enforced with structured outputs, and anything that does not end normally (refusal, cut off, schema failure) is discarded.
"""
from __future__ import annotations

import json

from swarm import secrets
from swarm.llm import LLM, SYSTEM

try:
    import anthropic
except ImportError:
    anthropic = None

# models that accept the server-side refusal fallback (a declined request is re-run on another model inside the same call)
FALLBACK_MODELS = ("claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-6", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-6",
                   "claude-sonnet-5-5")
PRICE_PER_MTOK = {"claude-opus-5-6": (4.0, 20.0), "claude-opus-5-5": (4.0, 20.0), "claude-sonnet-5-6": (2.0, 10.0),
                  "claude-haiku-5-5": (0.10, 0.50)}


class ClaudeLLM(LLM):
    def __init__(self, model: str, api_key: str | None = None, effort: str = "medium", max_calls_per_hour: int = 60,
                 timeout: float = 45.0, client=None):
        super().__init__(api_key, model, "", max_calls_per_hour, timeout)
        secrets.register(api_key)
        self.effort, self.client = effort, client
        if client is None:
            if anthropic is None:
                self.off_reason = "the anthropic package is not installed (pip install anthropic)"
            else:
                try:                        # with no key given the SDK looks for an `ant auth login` profile
                    self.client = anthropic.Anthropic(api_key=api_key or None, timeout=timeout, max_retries=1)
                except Exception as e:  # noqa: BLE001 - a setup problem turns the layer off, never the desk
                    self.off_reason = secrets.scrub(f"{type(e).__name__}: {e}")[:200]
        self.enabled = self.client is not None

    def _chat(self, user: str, max_tokens: int = 300, schema: dict | None = None) -> dict | None:
        if not self._budget_ok():
            return None
        # thinking is adaptive and counts toward max_tokens, so the caller's small limit is not used here
        req = {"model": self.model, "max_tokens": 16000, "system": SYSTEM, "messages": [{"role": "user", "content": user}],
               "output_config": {"effort": self.effort}}
        if schema:
            req["output_config"]["format"] = {"type": "json_schema", "schema": schema}
        create = self.client.messages.create
        if self.model in FALLBACK_MODELS:
            create = self.client.beta.messages.create
            req.update(betas=["server-side-fallback-2026-07-01"], fallbacks="default")
        try:
            r = create(**req)
        except Exception as e:  # noqa: BLE001 - classified below
            return self._failed(e)
        price = PRICE_PER_MTOK.get(self.model)
        if price:
            self.cost_usd = (self.cost_usd or 0.0) + (r.usage.input_tokens * price[0] + r.usage.output_tokens * price[1]) / 1e6
        obj = None
        if r.stop_reason == "end_turn":
            try:
                obj = json.loads(next((b.text for b in reversed(r.content) if b.type == "text"), ""))
            except ValueError:
                pass
        if not isinstance(obj, dict):
            self.stats["rejected_output"] += 1
            self.last_error = f"no usable reply (stop reason: {r.stop_reason})"
            return None
        self._fails = 0
        self.stats["ok"] += 1
        return obj

    def _failed(self, e: Exception) -> None:
        self.stats["failed"] += 1
        self.last_error = secrets.scrub(f"{type(e).__name__}: {e}")[:200]
        # a bad key, model or request will not fix itself: stop at once instead of repeating it
        fatal = anthropic is not None and isinstance(
            e, (anthropic.AuthenticationError, anthropic.PermissionDeniedError, anthropic.NotFoundError, anthropic.BadRequestError))
        self._fails = 5 if fatal else self._fails + 1
        if fatal:
            self.off_reason = self.last_error
        return None
