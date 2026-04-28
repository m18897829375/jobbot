"""TH.14 — Build mode dry-run integration test.

Simulates a high-level brief and verifies the full build pipeline:
  contract → gen → eval (6-dim) → PASSED
"""

import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "code_harness"))

from contract import Contract, ContractMode
from handoff import RunDir
from context_manager import ContextManager
from planner import Planner
from generator import Generator
from evaluator import Evaluator
sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import FakeLLMClient


SAMPLE_BRIEF = """
Add a health-check endpoint at GET /api/v1/health that returns:
```json
{"status": "ok", "version": "0.1.0"}
```
Requirements:
- No authentication required
- Response time < 50ms
- CORS enabled for frontend origin
"""


def test_planner_decomposes_brief_into_contract(tmp_path: Path) -> None:
    """Build-mode planner must produce a contract with files and acceptance criteria."""
    ctx_mgr = ContextManager()
    tmp_runs = tmp_path / "runs"

    planner_response = json.dumps({
        "title": "Add /api/v1/health endpoint",
        "description": "Create a health-check endpoint returning status and version.",
        "files_to_create": [
            "backend/app/api/health_router.py",
        ],
        "files_to_modify": [
            "backend/app/main.py",
        ],
        "acceptance_criteria": [
            {"id": "AC1", "description": "GET /api/v1/health returns 200", "check_method": "test"},
            {"id": "AC2", "description": "Response body matches schema", "check_method": "test"},
            {"id": "AC3", "description": "No auth required", "check_method": "test"},
            {"id": "AC4", "description": "CORS headers present", "check_method": "test"},
        ],
        "scoring_dimensions": [
            "security", "error_handling", "boundary_conditions",
            "api_stability", "test_coverage", "code_style",
        ],
    })

    fake_llm = FakeLLMClient([planner_response])
    planner = Planner(fake_llm, ctx_mgr)
    run_dir = RunDir(tmp_runs, "test-build-01")
    contract = planner.plan_build(SAMPLE_BRIEF, run_dir)

    assert contract.mode == ContractMode.BUILD
    assert len(contract.files_to_create) >= 1
    assert len(contract.acceptance_criteria) >= 1
    assert contract.mode == ContractMode.BUILD


def test_generator_produces_diff_for_build(tmp_path: Path) -> None:
    """Generator must produce a valid diff for build-mode tasks."""
    ctx_mgr = ContextManager()
    tmp_runs = tmp_path / "runs"

    contract = Contract(
        mode=ContractMode.BUILD,
        title="Add health endpoint",
        description="Create GET /api/v1/health",
        files_to_create=["backend/app/api/health_router.py"],
        files_to_modify=["backend/app/main.py"],
        acceptance_criteria=[],
    )

    gen_response = """Here is the implementation:

```diff
--- /dev/null
+++ b/backend/app/api/health_router.py
@@ -0,0 +1,10 @@
+from fastapi import APIRouter
+
+router = APIRouter()
+
+@router.get("/health")
+async def health():
+    return {"status": "ok", "version": "0.1.0"}

--- a/backend/app/main.py
+++ b/backend/app/main.py
@@ -5,6 +5,8 @@
 app = FastAPI()
+
+from app.api.health_router import router as health_router
+app.include_router(health_router, prefix="/api/v1")
```

## Summary
Added health endpoint and wired it into main app.
"""
    fake_llm = FakeLLMClient([gen_response])
    generator = Generator(fake_llm, ctx_mgr, Path("/tmp/repo"))
    run_dir = RunDir(tmp_runs, "test-build-gen-01")
    run_dir.write_contract(contract)

    diff = generator.generate(contract, run_dir, 1)
    assert "health_router" in diff
    assert "/health" in diff


def test_evaluator_passes_good_build_diff(tmp_path: Path) -> None:
    """Evaluator must pass a well-formed build diff."""
    ctx_mgr = ContextManager()
    tmp_runs = tmp_path / "runs"

    contract = Contract(mode=ContractMode.BUILD, title="Test", description="Test")
    diff = "Good diff content"

    evaluator_response = json.dumps({
        "iteration": 1,
        "scores": {
            "security": {"score": "PASS", "note": "OK"},
            "error_handling": {"score": "PASS", "note": "OK"},
            "boundary_conditions": {"score": "PASS", "note": "OK"},
            "api_stability": {"score": "PASS", "note": "OK"},
            "test_coverage": {"score": "PASS", "note": "OK"},
            "code_style": {"score": "PASS", "note": "OK"},
        },
        "decision": "PASS",
        "summary": "All good",
        "actionable_feedback": [],
    })

    fake_llm = FakeLLMClient([evaluator_response])
    evaluator = Evaluator(fake_llm, ctx_mgr)
    run_dir = RunDir(tmp_runs, "test-build-eval-01")
    run_dir.write_contract(contract)

    review = evaluator.evaluate(contract, diff, run_dir, 1)
    assert review["decision"] == "PASS"
    assert run_dir.has_passed()


def test_full_pipeline_smoke_contract() -> None:
    """Smoke-test contract must have all required fields."""
    from contract import build_smoke_contract

    sandbox_readme = Path("/tmp/sandbox/README.md")
    contract = build_smoke_contract(sandbox_readme)

    assert contract.mode == ContractMode.SMOKE
    assert len(contract.files_to_modify) == 1
    assert len(contract.acceptance_criteria) >= 1
    assert "README.md" in contract.files_to_modify[0]


def test_context_manager_thresholds() -> None:
    """Context manager must trigger compact at correct thresholds."""
    ctx_mgr = ContextManager()
    gen_ctx = ctx_mgr.register("generator", "test system prompt")
    gen_ctx.compact_absolute = 256_000

    # Under threshold
    assert not gen_ctx.should_compact

    # Simulate filling context
    gen_ctx.history = [{"role": "user", "content": "x" * int(256_000 * 3.5)}]
    assert gen_ctx.should_compact
