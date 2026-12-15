"""In-memory token counters owned by one MemoryProcessor, reset on reload."""

from __future__ import annotations

import math
from typing import Any


def _tokens(usage: Any, *keys: str) -> int | None:
    for key in keys:
        value = usage.get(key) if isinstance(usage, dict) else getattr(usage, key, None)
        if type(value) in (int, float) and 0 <= value < 2**53 and math.isfinite(value):
            return int(value)
    return None


def _counts(usage: Any) -> tuple[int, int] | None:
    """Normalize AstrBot TokenUsage and OpenAI-style responses."""
    prompt = _tokens(usage, "prompt_tokens", "input_tokens", "input")
    if prompt is None:
        other = _tokens(usage, "input_other")
        cached = _tokens(usage, "input_cached")
        if other is not None or cached is not None:
            prompt = (other or 0) + (cached or 0)
    completion = _tokens(usage, "completion_tokens", "output_tokens", "output")
    total = _tokens(usage, "total_tokens", "total")
    if total is not None:
        if prompt is None:
            prompt = max(0, total - (completion or 0))
        if completion is None:
            completion = max(0, total - prompt)
    if not prompt and not completion:
        return None
    return prompt or 0, completion or 0


class UsageMetrics:
    """Successful calls only. Do not retain prompts, replies or provider objects."""

    def __init__(self) -> None:
        self._input = self._output = self._calls = self._estimated = self._fallback = 0
        self._providers: dict[str, int] = {}

    def record(
        self,
        response: Any,
        input_chars: int,
        output_chars: int,
        provider_id: str,
        fallback: bool,
    ) -> None:
        try:
            counts = _counts(getattr(response, "usage", None))
        except Exception:  # noqa: BLE001 - third-party usage errors must never trigger retries.
            counts = None
        if counts is None:
            counts = ((input_chars + 1) // 2, (output_chars + 1) // 2)
            self._estimated += 1
        self._calls += 1
        self._input += counts[0]
        self._output += counts[1]
        self._fallback += int(fallback)
        key = provider_id or "unknown"
        if len(self._providers) >= 128 and key not in self._providers:
            key = "other"
        self._providers[key] = self._providers.get(key, 0) + 1

    def snapshot(self) -> dict[str, Any]:
        return {
            "calls": self._calls,
            "input_tokens": self._input,
            "output_tokens": self._output,
            "total_tokens": self._input + self._output,
            "estimated_calls": self._estimated,
            "fallback_calls": self._fallback,
            "providers": self._providers.copy(),
        }
