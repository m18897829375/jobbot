"""Shared test fixtures and helpers for integration tests."""

import sys
from pathlib import Path
from typing import Any

import pytest

# Ensure harness code is importable
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "code_harness"))

from llm_client import LLMClient, AgentConfig


class FakeLLMClient(LLMClient):
    """Fake LLM that returns pre-canned responses for deterministic tests."""

    def __init__(self, responses: list[str]):
        self._responses = responses
        self._idx = 0
        self.config = AgentConfig(
            name="test",
            api_key="fake",
            base_url="http://fake",
            model="fake",
        )

    def chat(self, system: str, messages, max_tokens=4096, temperature=0.0) -> str:
        if self._idx >= len(self._responses):
            return '{"decision": "PASS", "scores": {}}'
        r = self._responses[self._idx]
        self._idx += 1
        return r

    def chat_multi(self, system: str, messages, max_tokens=4096, temperature=0.0) -> str:
        return self.chat(system, "", max_tokens, temperature)

    def close(self) -> None:
        pass
