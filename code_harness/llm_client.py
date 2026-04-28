"""LLM client — OpenAI-compatible /chat/completions for all three agents.

All three providers (DeepSeek, DashScope/Qwen) expose an OpenAI-compatible
interface. Auth uses `Authorization: Bearer <key>`.

Thinking/reasoning support per provider:
  - DeepSeek (deepseek-v4-pro):  no extra param needed; model reasons internally
  - DashScope Qwen3 models:      pass `enable_thinking: true` in the body

Per-agent profiles:
  - Planner:   1M window,   effort=high (16K thinking budget)
  - Generator: 1M window,   effort=max  (32K thinking budget)
  - Evaluator: 200K window, effort=max  (32K thinking budget)
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Any

import httpx
import structlog
from dotenv import load_dotenv

load_dotenv()

logger = structlog.get_logger()


EFFORT_BUDGETS: dict[str, int] = {
    "low":    4_096,
    "medium": 8_192,
    "high":  16_384,
    "max":   32_768,
}

_AGENT_PROFILES: dict[str, dict[str, Any]] = {
    "CODE_PLANNER":   {"context_window": 1_000_000, "effort": "high"},
    "CODE_GENERATOR": {"context_window": 1_000_000, "effort": "max"},
    "CODE_EVALUATOR": {"context_window":   200_000, "effort": "max"},
}


def _strip_model_annotation(model: str) -> str:
    """Remove non-standard suffixes like [1m], [200k] from model names."""
    if "[" in model:
        return model[:model.index("[")].rstrip()
    return model


def _is_qwen(model: str) -> bool:
    return "qwen" in model.lower()


@dataclass
class AgentConfig:
    name: str
    api_key: str
    base_url: str
    model: str
    thinking_enabled: bool = True
    thinking_effort: str = "max"
    thinking_budget_tokens: int = 0
    context_window: int = 200_000
    max_retries: int = 3
    timeout: float = 300.0

    def __post_init__(self) -> None:
        if self.thinking_effort not in EFFORT_BUDGETS:
            raise ValueError(
                f"Unknown thinking_effort '{self.thinking_effort}'. "
                f"Must be one of: {sorted(EFFORT_BUDGETS.keys())}"
            )
        if self.thinking_budget_tokens <= 0:
            self.thinking_budget_tokens = EFFORT_BUDGETS[self.thinking_effort]
        # Strip provider-specific annotations from model name (e.g. [1m])
        self.model = _strip_model_annotation(self.model)

    @classmethod
    def from_env(cls, agent: str) -> "AgentConfig":
        """Load agent config from env vars.

        agent: one of "CODE_PLANNER", "CODE_GENERATOR", "CODE_EVALUATOR"
        """
        prefix = agent.upper()
        if prefix not in _AGENT_PROFILES:
            raise ValueError(f"Unknown agent: {agent}")
        profile = _AGENT_PROFILES[prefix]
        cfg = cls(
            name=agent.lower(),
            api_key=os.getenv(f"{prefix}_API_KEY", ""),
            base_url=os.getenv(f"{prefix}_BASE_URL", "https://api.deepseek.com/v1"),
            model=os.getenv(f"{prefix}_MODEL", ""),
            thinking_effort=profile["effort"],
            context_window=profile["context_window"],
        )
        if not cfg.api_key:
            raise ValueError(f"Missing env var: {prefix}_API_KEY")
        if not cfg.model:
            raise ValueError(f"Missing env var: {prefix}_MODEL")
        return cfg


class LLMClient:
    """Thin OpenAI-compatible client using httpx.

    Compatible with DeepSeek and DashScope (Alibaba) OpenAI endpoints.
    """

    def __init__(self, config: AgentConfig) -> None:
        self.config = config
        self._client = httpx.Client(
            timeout=config.timeout,
            headers={
                "Authorization": f"Bearer {config.api_key}",
                "Content-Type": "application/json",
            },
        )
        self.base_url = config.base_url.rstrip("/")

    def _build_body(
        self,
        messages: list[dict[str, Any]],
        max_tokens: int = 4096,
        temperature: float = 0.0,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self.config.model,
            "max_tokens": max_tokens,
            "messages": messages,
            "temperature": temperature,
        }
        if self.config.thinking_enabled and _is_qwen(self.config.model):
            # Qwen3 thinking mode
            body["enable_thinking"] = True
        return body

    def chat(
        self,
        system: str,
        user_message: str,
        max_tokens: int = 4096,
        temperature: float = 0.0,
    ) -> str:
        messages: list[dict[str, Any]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": user_message})
        body = self._build_body(messages, max_tokens, temperature)
        return self._post_with_retry("/chat/completions", body)

    def chat_multi(
        self,
        system: str,
        messages: list[dict[str, Any]],
        max_tokens: int = 4096,
        temperature: float = 0.0,
    ) -> str:
        full_messages: list[dict[str, Any]] = []
        if system:
            full_messages.append({"role": "system", "content": system})
        full_messages.extend(messages)
        body = self._build_body(full_messages, max_tokens, temperature)
        return self._post_with_retry("/chat/completions", body)

    def _post_with_retry(self, path: str, body: dict[str, Any]) -> str:
        url = f"{self.base_url}{path}"
        last_error: Exception | None = None

        for attempt in range(self.config.max_retries + 1):
            try:
                resp = self._client.post(url, json=body)
                resp.raise_for_status()
                data = resp.json()
                # OpenAI-compatible response format
                return data["choices"][0]["message"]["content"] or ""
            except httpx.HTTPStatusError as e:
                last_error = e
                logger.warning(
                    "llm_http_error",
                    agent=self.config.name,
                    attempt=attempt + 1,
                    status=e.response.status_code,
                    body=e.response.text[:500],
                )
                if attempt < self.config.max_retries:
                    backoff = 2 ** attempt
                    logger.info("llm_retry", agent=self.config.name, backoff_s=backoff)
                    time.sleep(backoff)
                else:
                    raise
            except (httpx.TimeoutException, httpx.ConnectError) as e:
                last_error = e
                logger.warning(
                    "llm_network_error",
                    agent=self.config.name,
                    attempt=attempt + 1,
                    error=str(e),
                )
                if attempt < self.config.max_retries:
                    backoff = 2 ** attempt
                    time.sleep(backoff)
                else:
                    raise

        raise RuntimeError(
            f"LLM call failed after {self.config.max_retries} retries"
        ) from last_error

    def close(self) -> None:
        self._client.close()


# ---- Convenience factory ----

PLANNER = "CODE_PLANNER"
GENERATOR = "CODE_GENERATOR"
EVALUATOR = "CODE_EVALUATOR"


def make_client(agent: str) -> LLMClient:
    cfg = AgentConfig.from_env(agent)
    logger.info(
        "llm_client_created",
        agent=cfg.name,
        model=cfg.model,
        thinking=cfg.thinking_enabled,
        effort=cfg.thinking_effort,
        thinking_budget=cfg.thinking_budget_tokens,
        context_window=cfg.context_window,
    )
    return LLMClient(cfg)
