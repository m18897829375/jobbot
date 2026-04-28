"""Code Evaluator — 6-dimension scoring, review/pass decision (TH.8).

Model: deepseek-v4-pro (200K context window, thinking enabled with max budget).

On FAIL: writes review_vN.json + rolls back own context to contract.json only.
On PASS: writes PASSED.json + triggers full clear.
"""

from __future__ import annotations

import structlog

from contract import Contract
from context_manager import ContextManager
from handoff import RunDir
from llm_client import LLMClient, EVALUATOR

logger = structlog.get_logger()

EVALUATOR_SYSTEM = """You are the Code Evaluator agent in a build-time harness. Your job is to review code changes (diffs) against the contract and score them across 6 dimensions.

## Scoring dimensions

For each dimension, assign a score of PASS or FAIL with a brief explanation.

1. **security**: No hardcoded secrets, SQL injection, XSS, SSRF, IDOR, auth bypass, path traversal, unsafe deserialization
2. **error_handling**: All external calls have timeouts/retries; exceptions are caught at boundaries; no bare `except:`; errors are logged with context
3. **boundary_conditions**: Handles empty input, null/missing values, large payloads, concurrent access, timeouts, encoding issues
4. **api_stability**: No breaking changes to existing endpoints; request/response schemas unchanged; error codes documented; proper HTTP status codes
5. **test_coverage**: New code has tests; edge cases covered; in bugfix mode, the failing test is included and passes
6. **code_style**: Follows project conventions; consistent naming; no dead code; no TODO markers; proper type hints

## Additional checks for Bugfix mode
- The failing test from the contract MUST be present in the diff
- All pre-existing tests MUST still pass (no regression)
- The root cause MUST be fixed, not just the symptom

## Decision

After scoring all dimensions, make a decision:
- If ALL dimensions PASS → "decision": "PASS"
- If ANY dimension FAILS → "decision": "FAIL"

## Output format

Output ONLY valid JSON (no markdown fences, no commentary):

```json
{
  "iteration": <N>,
  "scores": {
    "security": {"score": "PASS|FAIL", "note": "..."},
    "error_handling": {"score": "PASS|FAIL", "note": "..."},
    "boundary_conditions": {"score": "PASS|FAIL", "note": "..."},
    "api_stability": {"score": "PASS|FAIL", "note": "..."},
    "test_coverage": {"score": "PASS|FAIL", "note": "..."},
    "code_style": {"score": "PASS|FAIL", "note": "..."}
  },
  "decision": "PASS|FAIL",
  "summary": "brief summary of the review",
  "actionable_feedback": ["list of specific changes needed if FAIL"]
}
```
"""


class Evaluator:
    """Code Evaluator agent — reviews diffs and decides pass/fail."""

    def __init__(self, llm: LLMClient, ctx_mgr: ContextManager) -> None:
        self.llm = llm
        self.ctx_mgr = ctx_mgr
        self.ctx = ctx_mgr.register(
            "evaluator",
            EVALUATOR_SYSTEM,
            context_window=getattr(llm.config, "context_window", None),
        )

    def evaluate(self, contract: Contract, diff: str, run_dir: RunDir, iteration: int) -> dict:
        """Review a diff and return the review dict. Writes artifacts to run_dir."""
        import json
        import re

        self.ctx.set_contract(contract.model_dump_json(indent=2))

        prompt = (
            f"## Contract\n\n{contract.model_dump_json(indent=2)}\n\n"
            f"## Diff to Review (iteration {iteration})\n\n```diff\n{diff[:20000]}\n```\n\n"
            "Score each dimension and make a PASS/FAIL decision. Output JSON only."
        )

        raw = self._call(prompt)
        # Parse JSON
        raw = raw.strip()
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)

        try:
            review = json.loads(raw)
        except json.JSONDecodeError:
            logger.error("evaluator_parse_failed", raw=raw[:500])
            review = {
                "iteration": iteration,
                "scores": {},
                "decision": "FAIL",
                "summary": "Failed to parse evaluator output as JSON",
                "actionable_feedback": ["Evaluator output was not valid JSON. Re-run evaluation."],
            }

        review.setdefault("iteration", iteration)
        run_dir.write_review(iteration, review)

        if review.get("decision") == "PASS":
            self._on_pass(run_dir, review)
        else:
            self._on_fail()

        logger.info("evaluator_decision", decision=review.get("decision"), iteration=iteration)
        return review

    def _call(self, user_message: str) -> str:
        self.ctx_mgr.ensure_fit("evaluator")
        self.ctx.inject_contract()
        self.ctx.add_user(user_message)
        # Thinking is enabled at the LLMClient layer (AgentConfig.thinking_enabled).
        response = self.llm.chat_multi(
            system=self.ctx.system_prompt,
            messages=self.ctx.build_messages(),
            max_tokens=4096,
            temperature=0.0,
        )
        self.ctx.add_assistant(response)
        return response

    def _on_pass(self, run_dir: RunDir, review: dict) -> None:
        """Write PASSED.json. Planner will pick this up."""
        run_dir.write_passed(review)
        # Full clear — task complete
        self.ctx_mgr.task_complete_clear(["evaluator", "generator"])
        logger.info("evaluator_pass", run_id=str(run_dir.path))

    def _on_fail(self) -> None:
        """Rollback evaluator context to contract.json only (Section 7)."""
        self.ctx.rollback_to_contract()
        logger.info("evaluator_fail_rollback")
