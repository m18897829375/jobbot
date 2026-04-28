"""Smoke test — sandbox task, full plan→gen↔eval→PASSED pipeline (TH.12).

Verifies:
  1. Contract is written (Planner → Evaluator at start)
  2. Generator produces a non-empty diff
  3. Evaluator reviews and passes
  4. PASSED.json is written (Evaluator → Planner at end)
  5. Diff is reverted (sandbox README unchanged)
  6. Communication path: Eval ↔ Planner only at dispatch and PASSED
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# Add parent to path so we can import harness modules
sys.path.insert(0, str(Path(__file__).resolve().parent))

from contract import build_smoke_contract
from handoff import RunDir
from context_manager import ContextManager
from generator import Generator
from evaluator import Evaluator
from llm_client import make_client, GENERATOR, EVALUATOR
from git_automation import GitAutomation
from orchestrator import Orchestrator


REPO_ROOT = Path(__file__).resolve().parent.parent
RUNS_ROOT = Path(__file__).resolve().parent / "runs"
SANDBOX_README = Path(__file__).resolve().parent / "sandbox" / "README.md"


def run_smoke_test() -> dict:
    """Run the full smoke test. Returns result dict."""
    # Ensure sandbox README exists
    SANDBOX_README.parent.mkdir(parents=True, exist_ok=True)
    if not SANDBOX_README.exists():
        SANDBOX_README.write_text("# Sandbox\n\nHarness smoke-test target.\n", encoding="utf-8")

    # Snapshot original content to verify revert
    original = SANDBOX_README.read_text(encoding="utf-8")

    orch = Orchestrator(REPO_ROOT, RUNS_ROOT)
    result = {}
    try:
        result = orch.run_smoke()

        # Verify revert
        current = SANDBOX_README.read_text(encoding="utf-8")
        result["revert_verified"] = (current == original)
        if not result["revert_verified"]:
            result["revert_note"] = "sandbox/README.md was NOT reverted to original"

        # Run communication path verification
        run_id = result.get("run_id", "")
        if run_id:
            run_dir = RunDir(RUNS_ROOT, run_id)
            comms = orch.verify_comms(run_dir)
            result["comms_check"] = comms
            if not comms["valid"]:
                result["comms_issues"] = comms["issues"]

        return result
    finally:
        orch.close()


if __name__ == "__main__":
    result = run_smoke_test()
    if result.get("passed"):
        print("PASSED")
        print(f"  run_id: {result.get('run_id')}")
        print(f"  iteration: {result.get('iteration')}")
        print(f"  revert_verified: {result.get('revert_verified')}")
        comms = result.get("comms_check", {})
        if comms:
            print(f"  comms_valid: {comms.get('valid')}")
            for issue in comms.get("issues", []):
                print(f"    - {issue}")
        sys.exit(0)
    else:
        print(f"FAILED: {result.get('reason')}")
        sys.exit(1)
