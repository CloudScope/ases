"""LLM provider abstraction.

The platform's *orchestration* is deterministic and identical regardless of
which provider is active. Only the agents' internal reasoning is pluggable:

- ``DeterministicProvider`` (default) performs no network I/O. Agents fall back
  to their built-in, rule-based generators. This guarantees the prototype is
  runnable end-to-end with no API key — a deliberate reliability trade-off.
- ``AnthropicProvider`` routes an agent's reasoning prompt to Claude when
  ``ASES_LLM=on`` and the ``anthropic`` SDK + credentials are available. It is a
  strict augmentation: if a call fails, the agent still falls back to its
  deterministic path, so a bad key never breaks a run.
"""
from __future__ import annotations

import json
from typing import Optional, Protocol, runtime_checkable

from ases.config import settings


@runtime_checkable
class LLMProvider(Protocol):
    name: str

    def available(self) -> bool:
        """Whether this provider can actually service a request right now."""
        ...

    def complete(self, system: str, prompt: str, *, json_mode: bool = False) -> Optional[str]:
        """Return model text, or ``None`` to signal 'fall back to deterministic'."""
        ...


class DeterministicProvider:
    """No-op provider. Always returns ``None`` so agents use their templates."""

    name = "deterministic"

    def available(self) -> bool:
        return False

    def complete(self, system: str, prompt: str, *, json_mode: bool = False) -> Optional[str]:
        return None


class AnthropicProvider:
    """Claude-backed provider. Best-effort; never raises into the pipeline."""

    name = "anthropic"

    def __init__(self, model: Optional[str] = None, max_tokens: Optional[int] = None) -> None:
        self.model = model or settings.llm_model
        self.max_tokens = max_tokens or settings.llm_max_tokens
        self._client = None

    def _ensure_client(self):
        if self._client is not None:
            return self._client
        try:
            import anthropic  # type: ignore

            self._client = anthropic.Anthropic()
        except Exception:
            self._client = None
        return self._client

    def available(self) -> bool:
        return self._ensure_client() is not None

    def complete(self, system: str, prompt: str, *, json_mode: bool = False) -> Optional[str]:
        client = self._ensure_client()
        if client is None:
            return None
        try:
            if json_mode:
                system = system + "\n\nRespond with a single valid JSON object and nothing else."
            resp = client.messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                system=system,
                messages=[{"role": "user", "content": prompt}],
            )
            text = "".join(b.text for b in resp.content if getattr(b, "type", None) == "text")
            if json_mode:
                # Validate; if the model wrapped JSON in prose, extract the object.
                text = _extract_json(text)
                json.loads(text)  # raises if invalid -> fall back
            return text
        except Exception:
            # Any failure (no key, rate limit, bad JSON) -> deterministic fallback.
            return None


def _extract_json(text: str) -> str:
    text = text.strip()
    if text.startswith("{"):
        return text
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return text[start : end + 1]
    return text


class BedrockProvider:
    """Amazon Bedrock provider (for AWS deployments).

    Uses the model-agnostic Bedrock **Converse** API, so it works with Amazon
    Nova (default: Nova Pro) *and* Claude and other Converse-capable models
    without changing code — just set ``ASES_BEDROCK_MODEL``. Best-effort like
    :class:`AnthropicProvider`: any failure returns ``None`` so the agent falls
    back to its deterministic path — a misconfigured model id or a missing IAM
    permission never breaks a pipeline run.
    """

    name = "bedrock"

    def __init__(self, model: Optional[str] = None, max_tokens: Optional[int] = None) -> None:
        import os

        self.model = model or os.getenv("ASES_BEDROCK_MODEL", "amazon.nova-pro-v1:0")
        self.max_tokens = max_tokens or settings.llm_max_tokens
        self.region = settings.aws_region
        self._client = None

    def _ensure_client(self):
        if self._client is not None:
            return self._client
        try:
            import boto3  # type: ignore

            self._client = boto3.client("bedrock-runtime", region_name=self.region)
        except Exception:
            self._client = None
        return self._client

    def available(self) -> bool:
        return self._ensure_client() is not None

    def complete(self, system: str, prompt: str, *, json_mode: bool = False) -> Optional[str]:
        client = self._ensure_client()
        if client is None:
            return None
        try:
            if json_mode:
                system = system + "\n\nRespond with a single valid JSON object and nothing else."
            kwargs = {
                "modelId": self.model,
                "messages": [{"role": "user", "content": [{"text": prompt}]}],
                "inferenceConfig": {"maxTokens": self.max_tokens},
            }
            if system:
                kwargs["system"] = [{"text": system}]
            resp = client.converse(**kwargs)
            blocks = resp["output"]["message"]["content"]
            text = "".join(b.get("text", "") for b in blocks if "text" in b)
            if json_mode:
                text = _extract_json(text)
                json.loads(text)
            return text or None
        except Exception:
            return None


def get_provider() -> LLMProvider:
    """Resolve the active provider from settings.

    ``ASES_LLM=on`` enables LLM augmentation. ``ASES_LLM_BACKEND`` selects
    ``bedrock`` (AWS) or ``anthropic`` (direct API, the default). Either way,
    an unavailable provider degrades to deterministic — never an error.
    """
    import os

    if settings.llm_enabled:
        backend = os.getenv("ASES_LLM_BACKEND", "anthropic").lower()
        provider = BedrockProvider() if backend == "bedrock" else AnthropicProvider()
        if provider.available():
            return provider
    return DeterministicProvider()
