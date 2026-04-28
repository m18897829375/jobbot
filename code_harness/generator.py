"""Code Generator — reads contract, writes code, produces diffs (TH.7).

Model: qwen3.6-plus (1M context window, thinking enabled with max budget).
Bugfix mode enforces TDD: write failing test first, then fix.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import structlog

from contract import Contract, ContractMode
from context_manager import ContextManager
from handoff import RunDir
from llm_client import LLMClient, GENERATOR

logger = structlog.get_logger()

GENERATOR_SYSTEM = """You are the Code Generator agent in a build-time harness. Your job is to read a contract and produce a working implementation.

## Workflow

1. Read the contract carefully — understand what files to create/modify, what the acceptance criteria are.
2. For BUGFIX mode ONLY: write the failing test(s) FIRST (from the contract's failing_tests list), verify they fail, THEN write the fix.
3. For BUILD mode: write clean, production-quality code that satisfies all acceptance criteria.
4. Run relevant tests locally. If they fail, fix and re-run.
5. Produce a unified diff (git diff format) of all your changes.

## Quality requirements
- Follow existing code patterns in the repository
- No dead code, no stale comments, no TODO markers
- Handle edge cases: empty input, null values, network errors
- Use proper type hints (Python) or TypeScript types
- Security: no hardcoded secrets, SQL injection protection, input validation
- All API endpoints need proper error handling

## Output format
When you are done, output your changes as a unified diff. Wrap the diff in ```diff fences.
After the diff, include a brief "## Summary" section listing what files changed and why.

If you cannot complete the task, output:
```
## FAILED
Reason: <why>
Partial work: <description of what was attempted>
```
"""


class Generator:
    """Code Generator agent — produces patch files."""

    def __init__(self, llm: LLMClient, ctx_mgr: ContextManager, repo_root: Path) -> None:
        self.llm = llm
        self.ctx_mgr = ctx_mgr
        self.repo_root = repo_root
        self.ctx = ctx_mgr.register(
            "generator",
            GENERATOR_SYSTEM,
            context_window=getattr(llm.config, "context_window", None),
        )

    def generate(self, contract: Contract, run_dir: RunDir, iteration: int) -> str:
        """Execute one generation pass. Returns the diff text."""
        self.ctx.set_contract(contract.model_dump_json(indent=2))

        if iteration == 1:
            prompt = self._first_prompt(contract)
        else:
            # Read previous review and incorporate feedback
            review = run_dir.read_review(iteration - 1)
            prompt = self._revision_prompt(contract, review)

        raw = self._call(prompt, max_tokens=8192)
        diff = self._extract_diff(raw)
        run_dir.write_diff(iteration, diff)
        logger.info("generator_diff", iteration=iteration, diff_len=len(diff))
        return diff

    def _first_prompt(self, contract: Contract) -> str:
        parts = [f"## Contract\n\n{contract.model_dump_json(indent=2)}"]

        if contract.mode == ContractMode.BUGFIX and contract.failing_tests:
            parts.append(
                "## IMPORTANT: Bugfix Mode\n\n"
                "This is a BUGFIX. You MUST:\n"
                "1. First write the failing test(s) from the contract's `failing_tests` list\n"
                "2. Run the tests to confirm they FAIL (demonstrating the bug)\n"
                "3. Then implement the fix\n"
                "4. Run the tests again to confirm they PASS\n"
                "5. Also run any pre-existing tests to confirm no regression\n"
            )

        if contract.mode == ContractMode.SMOKE:
            parts.append(
                "## IMPORTANT: Smoke Test\n\n"
                "This is the SMOKE TEST. The ONLY change you may make is adding ONE HTML comment line "
                "at the top of the file listed in `files_to_modify`. "
                "The comment must be: `<!-- harness alive at <current ISO8601 timestamp> -->`\n"
                "DO NOT modify any other files. DO NOT add anything else."
            )

        if contract.files_to_create:
            parts.append(f"## Files to Create\n{chr(10).join(contract.files_to_create)}")
        if contract.files_to_modify:
            parts.append(f"## Files to Modify\n{chr(10).join(contract.files_to_modify)}")

        parts.append("## Task\nProduce a working implementation. Output a unified diff when done.")
        return "\n\n".join(parts)

    def _revision_prompt(self, contract: Contract, review: dict) -> str:
        return (
            f"## Contract\n\n{contract.model_dump_json(indent=2)}\n\n"
            f"## Previous Review Feedback\n\n```json\n{__import__('json').dumps(review, indent=2)}\n```\n\n"
            "Address ALL issues raised in the review. Produce a new unified diff."
        )

    def _call(self, user_message: str, max_tokens: int = 8192) -> str:
        self.ctx_mgr.ensure_fit("generator")
        self.ctx.inject_contract()
        self.ctx.add_user(user_message)
        # Thinking is enabled at the LLMClient layer (AgentConfig.thinking_enabled).
        response = self.llm.chat_multi(
            system=self.ctx.system_prompt,
            messages=self.ctx.build_messages(),
            max_tokens=max_tokens,
            temperature=0.0,
        )
        self.ctx.add_assistant(response)
        return response

    def _extract_diff(self, raw: str) -> str:
        """Extract unified diff from LLM output."""
        # Look for ```diff ... ``` blocks
        import re
        diff_match = re.search(r"```diff\s*\n(.*?)\n```", raw, re.DOTALL)
        if diff_match:
            return diff_match.group(1)
        # Look for ```patch ... ``` blocks
        diff_match = re.search(r"```(?:patch)?\s*\n(.*?)\n```", raw, re.DOTALL)
        if diff_match and ("---" in diff_match.group(1) or "+++" in diff_match.group(1)):
            return diff_match.group(1)
        # Fallback: return raw (may not be a valid diff)
        return raw
