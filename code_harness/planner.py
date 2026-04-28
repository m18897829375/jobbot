"""Code Planner — decomposes task briefs into executable contracts (TH.6).

Supports dual mode:
  - build: high-level spec → structured contract with files, acceptance criteria
  - bugfix: bug report → contract with failing test cases (TDD-enforced)

Also builds the pre-canned smoke-test contract.
"""

from __future__ import annotations

from pathlib import Path

import structlog

from contract import (
    AcceptanceCriterion,
    BugReport,
    Contract,
    ContractMode,
    FailingTest,
    build_smoke_contract,
)
from context_manager import ContextManager
from llm_client import LLMClient, PLANNER
from handoff import RunDir

logger = structlog.get_logger()

PLANNER_SYSTEM = """You are the Code Planner agent in a build-time harness. Your job is to decompose a task specification into a detailed, executable contract.

## Your output format
You MUST output a valid JSON object matching this schema:
```json
{
  "title": "short title",
  "description": "detailed description of what to build/fix",
  "files_to_create": ["path/to/new/file.py"],
  "files_to_modify": ["path/to/existing/file.py"],
  "reference_docs": ["path/to/spec.md"],
  "acceptance_criteria": [
    {"id": "AC1", "description": "...", "check_method": "test|manual|lint|typecheck"}
  ],
  "scoring_dimensions": ["security", "error_handling", "boundary_conditions", "api_stability", "test_coverage", "code_style"]
}
```

## Modes

### Build mode
Given a high-level brief, identify:
1. All files that need to be created or modified
2. Concrete, verifiable acceptance criteria
3. Any reference documents the generator should consult

### Bugfix mode
Given a bug report (title, severity, repro steps, expected vs actual behavior, related files):
1. Create at least one FailingTest — a test that MUST fail before the fix and pass after
2. Specify the expected fix scope
3. Define acceptance criteria that include: (a) the failing test now passes, (b) all other tests still pass, (c) no security/regression

For bugfix mode, ADDITIONALLY output:
```json
{
  ...same fields as above...,
  "bug_report": {
    "title": "...",
    "severity": "critical|high|medium|low",
    "repro_steps": ["step1", "step2"],
    "expected": "...",
    "actual": "...",
    "related_files": ["..."],
    "logs": null
  },
  "failing_tests": [
    {
      "file_path": "tests/test_xxx.py",
      "description": "what this test checks",
      "test_code": "def test_xxx():\\n    ..."
    }
  ]
}
```

## Rules
- Be specific. No vague instructions.
- Acceptance criteria must be verifiable.
- Every file listed in files_to_create or files_to_modify must exist in the acceptance context.
- If the task is a bugfix, the failing_tests list MUST NOT be empty.
- Output ONLY valid JSON, no markdown fences, no commentary.
"""


class Planner:
    """Code Planner agent — writes contract.json."""

    def __init__(self, llm: LLMClient, ctx_mgr: ContextManager) -> None:
        self.llm = llm
        self.ctx_mgr = ctx_mgr
        self.ctx = ctx_mgr.register(
            "planner",
            PLANNER_SYSTEM,
            context_window=getattr(llm.config, "context_window", None),
        )

    def plan_build(self, brief: str, run_dir: RunDir) -> Contract:
        """Build mode: decompose a high-level brief into a contract."""
        self.ctx.set_contract("")
        prompt = (
            f"## Task Brief (BUILD mode)\n\n{brief}\n\n"
            "Produce a contract JSON following the system-prompt schema."
        )
        raw = self._call(prompt)
        contract = self._parse_contract(raw, ContractMode.BUILD)
        run_dir.write_contract(contract)
        logger.info("planner_build_contract", run_id=contract.run_id, title=contract.title)
        return contract

    def plan_bugfix(self, bug: BugReport, run_dir: RunDir) -> Contract:
        """Bugfix mode: rewrite bug report as contract with failing test cases."""
        self.ctx.set_contract("")
        bug_json = bug.model_dump_json(indent=2)
        prompt = (
            f"## Bug Report (BUGFIX mode)\n\n```json\n{bug_json}\n```\n\n"
            "Analyze the bug. Create at least 1 failing test that demonstrates the bug. "
            "Produce a contract JSON following the system-prompt schema, including "
            "failing_tests and bug_report fields."
        )
        raw = self._call(prompt)
        contract_data = self._parse_contract(raw, ContractMode.BUGFIX)
        # Carry over the original bug report if the LLM didn't fill it
        if contract_data.bug_report is None:
            contract_data.bug_report = bug
        run_dir.write_contract(contract_data)
        logger.info("planner_bugfix_contract", run_id=contract_data.run_id, title=contract_data.title)
        return contract_data

    def plan_smoke(self, sandbox_readme: Path, run_dir: RunDir) -> Contract:
        """Smoke mode: use the pre-built sandbox contract."""
        contract = build_smoke_contract(sandbox_readme)
        run_dir.write_contract(contract)
        logger.info("planner_smoke_contract", run_id=contract.run_id)
        return contract

    def _call(self, user_message: str) -> str:
        self.ctx_mgr.ensure_fit("planner")
        self.ctx.inject_contract()
        self.ctx.add_user(user_message)
        response = self.llm.chat_multi(
            system=self.ctx.system_prompt,
            messages=self.ctx.build_messages(),
            max_tokens=4096,
            temperature=0.0,
        )
        self.ctx.add_assistant(response)
        return response

    def _parse_contract(self, raw: str, mode: ContractMode) -> Contract:
        import json
        import re

        # Strip markdown fences if present
        raw = raw.strip()
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)

        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            logger.error("contract_parse_failed", raw=raw[:500])
            # Fallback: minimal contract
            return Contract(mode=mode, title="Fallback", description=raw[:200])

        # Pop out known sub-objects and the mode (we pass mode explicitly)
        data.pop("mode", None)
        data.setdefault("title", "Untitled")
        data.setdefault("description", "")

        bug_report = data.pop("bug_report", None)
        failing_tests_raw = data.pop("failing_tests", [])
        acceptance_criteria_raw = data.pop("acceptance_criteria", [])

        failing_tests = [FailingTest(**ft) for ft in failing_tests_raw]
        acceptance_criteria = [AcceptanceCriterion(**ac) for ac in acceptance_criteria_raw]

        return Contract(
            mode=mode,
            bug_report=BugReport(**bug_report) if bug_report else None,
            failing_tests=failing_tests,
            acceptance_criteria=acceptance_criteria,
            **data,
        )
