"""Context Manager — compact / clear / rollback-to-contract (TH.5).

Implements Section 7 context engineering rules:
  - Code Planner (1M window): compact at >= 90% of context limit
  - Code Generator (1M window): compact at >= 256K tokens absolute
  - Code Evaluator (200K window):
      fail → rollback to contract.json only, discard review history
      pass → full clear
  - All: task complete (PASSED.json) → both Gen + Eval full clear

Token estimation uses ~3.5 chars ≈ 1 token as a cross-model heuristic.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import structlog

logger = structlog.get_logger()


DEFAULT_CONTEXT_WINDOWS: dict[str, int] = {
    "planner": 1_000_000,
    "generator": 1_000_000,
    "evaluator": 200_000,
}


@dataclass
class AgentContext:
    agent: str
    system_prompt: str = ""
    contract_text: str = ""
    history: list[dict[str, Any]] = field(default_factory=list)
    context_limit: int = 1_000_000  # overridden per-agent in ContextManager.register

    # Thresholds
    compact_pct: float = 0.9
    compact_absolute: int | None = None  # e.g. 256_000 for generator

    def estimate_tokens(self) -> int:
        """Rough token count: ~3.5 chars ≈ 1 token."""
        total_chars = len(self.system_prompt) + len(self.contract_text)
        for msg in self.history:
            content = msg.get("content", "")
            if isinstance(content, str):
                total_chars += len(content)
            elif isinstance(content, list):
                for block in content:
                    if isinstance(block, dict):
                        total_chars += len(str(block))
        return max(1, int(total_chars / 3.5))

    @property
    def tokens(self) -> int:
        return self.estimate_tokens()

    @property
    def should_compact(self) -> bool:
        if self.compact_absolute is not None:
            return self.tokens >= self.compact_absolute
        return self.tokens >= int(self.context_limit * self.compact_pct)

    def add_user(self, content: str) -> None:
        self.history.append({"role": "user", "content": content})

    def add_assistant(self, content: str) -> None:
        self.history.append({"role": "assistant", "content": content})

    def build_messages(self) -> list[dict[str, Any]]:
        return list(self.history)

    def compact(self, summary: str) -> None:
        """Replace history with a single summary-to-date message."""
        self.history = [{"role": "user", "content": f"[HISTORY SUMMARY]\n{summary}"}]
        logger.info("compact", agent=self.agent, summary_len=len(summary))

    def clear(self) -> None:
        """Drop runtime history, keep system_prompt + contract_text."""
        self.history = []
        logger.info("clear", agent=self.agent)

    def rollback_to_contract(self) -> None:
        """Drop all history + contract, keep only system_prompt. Used by Evaluator on fail."""
        self.history = []
        self.contract_text = ""
        logger.info("rollback_to_contract", agent=self.agent)

    def full_clear(self) -> None:
        """Drop everything except system_prompt."""
        self.history = []
        self.contract_text = ""
        logger.info("full_clear", agent=self.agent)

    def set_contract(self, contract_text: str) -> None:
        self.contract_text = contract_text

    def inject_contract(self) -> None:
        """Append contract as a system-level context message if present."""
        if self.contract_text:
            self.history.insert(
                0,
                {"role": "user", "content": f"[CONTRACT]\n{self.contract_text}"},
            )


class ContextManager:
    """Manages contexts for all three harness agents."""

    def __init__(self) -> None:
        self.contexts: dict[str, AgentContext] = {}

    def register(
        self,
        agent: str,
        system_prompt: str,
        context_window: int | None = None,
    ) -> AgentContext:
        """Register an agent context with per-spec window and thresholds.

        Section 7 rules:
          - planner   (1M): compact at 90% of window
          - generator (1M): absolute 256K trigger (per-spec, regardless of window)
          - evaluator (200K): compact at 90% of window;
                              rollback/full-clear handled by Evaluator code paths
        """
        limit = context_window or DEFAULT_CONTEXT_WINDOWS.get(agent, 200_000)
        ctx = AgentContext(agent=agent, system_prompt=system_prompt, context_limit=limit)
        if agent == "planner":
            ctx.compact_pct = 0.9
        elif agent == "generator":
            ctx.compact_absolute = 256_000
            ctx.compact_pct = 1.0  # disabled; only absolute matters
        elif agent == "evaluator":
            ctx.compact_pct = 0.9
        self.contexts[agent] = ctx
        logger.info("context_registered", agent=agent, context_limit=limit)
        return ctx

    def get(self, agent: str) -> AgentContext:
        if agent not in self.contexts:
            raise KeyError(f"Agent '{agent}' not registered")
        return self.contexts[agent]

    def ensure_fit(self, agent: str) -> bool:
        """Check if agent's context needs compaction. Returns True if compact was triggered."""
        ctx = self.get(agent)
        if ctx.should_compact:
            logger.warning("context_threshold_exceeded", agent=agent, tokens=ctx.tokens)
            return True
        return False

    def task_complete_clear(self, agents: list[str]) -> None:
        """Full clear for listed agents (called when PASSED.json lands)."""
        for agent in agents:
            if agent in self.contexts:
                self.contexts[agent].full_clear()
                logger.info("task_complete_clear", agent=agent)
