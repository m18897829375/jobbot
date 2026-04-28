"""TH.13 — Bugfix mode dry-run integration test.

Simulates a bug report and verifies the full pipeline:
  contract → gen (with failing tests first) → eval (6-dim) → PASSED/FAILED
"""

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "code_harness"))

from contract import BugReport, Severity, Contract, ContractMode, FailingTest
from handoff import RunDir
from context_manager import ContextManager
from llm_client import LLMClient, AgentConfig, GENERATOR, EVALUATOR, PLANNER
from planner import Planner
from generator import Generator
from evaluator import Evaluator
sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import FakeLLMClient


SAMPLE_BUG = BugReport(
    title="Resume upload returns 500 for files > 10MB",
    severity=Severity.HIGH,
    repro_steps=[
        "POST /api/v1/resumes with a 11MB PDF file",
        "Observe HTTP 500 response with traceback in logs",
    ],
    expected="HTTP 422 with user-friendly error message",
    actual="HTTP 500 with traceback",
    related_files=[
        "backend/app/api/resumes_router.py",
        "backend/app/services/resume_parser/dispatcher.py",
    ],
)


@pytest.fixture
def tmp_runs_dir(tmp_path: Path) -> Path:
    return tmp_path / "runs"


def test_planner_produces_contract_with_failing_tests(tmp_runs_dir: Path) -> None:
    """Planner must produce a contract that includes failing_tests for bugfix mode."""
    ctx_mgr = ContextManager()

    planner_response = json.dumps({
        "title": "Fix resume upload 500 for large files",
        "description": "Add file size validation before processing to return 422 instead of 500.",
        "files_to_modify": [
            "backend/app/api/resumes_router.py",
            "backend/app/services/resume_parser/dispatcher.py",
        ],
        "files_to_create": ["tests/unit/test_resume_size_validation.py"],
        "failing_tests": [
            {
                "file_path": "tests/unit/test_resume_size_validation.py",
                "description": "Uploading >10MB file returns 422, not 500",
                "test_code": (
                    "def test_oversized_resume_returns_422():\n"
                    "    client = TestClient(app)\n"
                    "    big_file = io.BytesIO(b'x' * (11 * 1024 * 1024))\n"
                    "    resp = client.post('/api/v1/resumes', files={'file': big_file})\n"
                    "    assert resp.status_code == 422\n"
                ),
            }
        ],
        "acceptance_criteria": [
            {"id": "AC1", "description": "Files >10MB return 422", "check_method": "test"},
            {"id": "AC2", "description": "Existing upload tests still pass", "check_method": "test"},
        ],
    })

    fake_llm = FakeLLMClient([planner_response])
    planner = Planner(fake_llm, ctx_mgr)
    run_dir = RunDir(tmp_runs_dir, "test-bugfix-01")
    contract = planner.plan_bugfix(SAMPLE_BUG, run_dir)

    assert contract.mode == ContractMode.BUGFIX
    assert contract.bug_report is not None
    assert contract.bug_report.title == SAMPLE_BUG.title
    assert len(contract.failing_tests) >= 1
    assert contract.failing_tests[0].file_path.endswith(".py")
    assert len(contract.acceptance_criteria) >= 2


def test_generator_includes_failing_test_code(tmp_runs_dir: Path) -> None:
    """Generator diff for bugfix must include the failing test code."""
    ctx_mgr = ContextManager()

    contract = Contract(
        mode=ContractMode.BUGFIX,
        title="Fix resume upload 500",
        description="Add validation.",
        bug_report=SAMPLE_BUG,
        files_to_modify=["backend/app/api/resumes_router.py"],
        files_to_create=["tests/unit/test_resume_size.py"],
        failing_tests=[
            FailingTest(
                file_path="tests/unit/test_resume_size.py",
                description="Oversized file returns 422",
                test_code="def test_oversized_returns_422():\n    pass",
            )
        ],
        acceptance_criteria=[],
    )

    # Generator response that includes the test
    gen_response = """Here is the fix:

```diff
--- a/backend/app/api/resumes_router.py
+++ b/backend/app/api/resumes_router.py
@@ -10,6 +10,10 @@
 async def upload_resume(file: UploadFile):
+    if file.size > 10 * 1024 * 1024:
+        raise HTTPException(status_code=422, detail="File too large")
     ...

--- /dev/null
+++ b/tests/unit/test_resume_size.py
@@ -0,0 +1,5 @@
+def test_oversized_returns_422():
+    pass
```

## Summary
Added file size check at the top of upload_resume.
"""
    fake_llm = FakeLLMClient([gen_response])
    generator = Generator(fake_llm, ctx_mgr, Path("/tmp/repo"))
    run_dir = RunDir(tmp_runs_dir, "test-bugfix-02")
    run_dir.write_contract(contract)

    diff = generator.generate(contract, run_dir, 1)
    # Diff must contain the test file
    assert "test_resume_size" in diff
    # Diff must contain the fix
    assert "file.size" in diff or "content-length" in diff.lower()


def test_evaluator_scores_6_dimensions(tmp_runs_dir: Path) -> None:
    """Evaluator must score all 6 dimensions."""
    ctx_mgr = ContextManager()

    contract = Contract(mode=ContractMode.BUGFIX, title="Test", description="Test")
    diff = "--- a/file.py\n+++ b/file.py\n@@ -1 +1 @@\n-old\n+new\n"

    evaluator_response = json.dumps({
        "iteration": 1,
        "scores": {
            "security": {"score": "PASS", "note": "No security issues"},
            "error_handling": {"score": "PASS", "note": "Proper try/except"},
            "boundary_conditions": {"score": "PASS", "note": "Null check present"},
            "api_stability": {"score": "PASS", "note": "No breaking changes"},
            "test_coverage": {"score": "PASS", "note": "Test included"},
            "code_style": {"score": "PASS", "note": "Follows conventions"},
        },
        "decision": "PASS",
        "summary": "All checks passed",
        "actionable_feedback": [],
    })

    fake_llm = FakeLLMClient([evaluator_response])
    evaluator = Evaluator(fake_llm, ctx_mgr)
    run_dir = RunDir(tmp_runs_dir, "test-eval-01")
    run_dir.write_contract(contract)

    review = evaluator.evaluate(contract, diff, run_dir, 1)
    assert review["decision"] == "PASS"
    assert len(review["scores"]) == 6
    for dim in ("security", "error_handling", "boundary_conditions", "api_stability", "test_coverage", "code_style"):
        assert dim in review["scores"], f"Missing dimension: {dim}"


def test_evaluator_fail_rolls_back_context(tmp_runs_dir: Path) -> None:
    """When evaluator fails, its context must rollback to contract only."""
    ctx_mgr = ContextManager()

    contract = Contract(mode=ContractMode.BUILD, title="Test", description="Test")
    diff = "bad diff"

    evaluator_response = json.dumps({
        "iteration": 1,
        "scores": {
            "security": {"score": "FAIL", "note": "Hardcoded API key found"},
            "error_handling": {"score": "PASS", "note": "OK"},
            "boundary_conditions": {"score": "PASS", "note": "OK"},
            "api_stability": {"score": "PASS", "note": "OK"},
            "test_coverage": {"score": "FAIL", "note": "No tests"},
            "code_style": {"score": "PASS", "note": "OK"},
        },
        "decision": "FAIL",
        "summary": "Security and test coverage issues",
        "actionable_feedback": ["Remove hardcoded API key", "Add unit tests"],
    })

    fake_llm = FakeLLMClient([evaluator_response])
    evaluator = Evaluator(fake_llm, ctx_mgr)
    run_dir = RunDir(tmp_runs_dir, "test-eval-fail-01")
    run_dir.write_contract(contract)

    review = evaluator.evaluate(contract, diff, run_dir, 1)
    assert review["decision"] == "FAIL"
    # After fail, evaluator context should be rolled back (history cleared)
    ctx = ctx_mgr.get("evaluator")
    assert len(ctx.history) == 0  # rolled back


def test_handoff_atomic_write(tmp_runs_dir: Path) -> None:
    """Artifacts must be written atomically (no tmp files left after write)."""
    run_dir = RunDir(tmp_runs_dir, "test-atomic")
    contract = Contract(mode=ContractMode.SMOKE, title="Test", description="Test")
    run_dir.write_contract(contract)

    # No .tmp files should remain
    tmp_files = list(run_dir.path.glob(".*.tmp*"))
    assert len(tmp_files) == 0

    # Contract should be readable and valid
    reloaded = run_dir.read_contract()
    assert reloaded.title == "Test"
    assert reloaded.mode == ContractMode.SMOKE
