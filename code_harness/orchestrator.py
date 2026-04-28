"""Orchestrator — topology driver, timeout, max_iter (TH.10).

Enforces the Structured Handoff communication topology:
  Planner → Generator  (contract.json, task start)
  Planner → Evaluator  (contract.json, task start only)
  Generator ↔ Evaluator (diff_vN.patch ↔ review_vN.json loop, max 10 iterations)
  Evaluator → Planner  (PASSED.json only, at pass)

Verification: Evaluator ↔ Planner communication is ONLY at these two moments:
  1. Evaluator receives contract from Planner (task start)
  2. Evaluator sends PASSED.json to Planner (task end)
"""

from __future__ import annotations

import time
from pathlib import Path

import structlog

from contract import Contract, ContractMode, BugReport, build_smoke_contract
from context_manager import ContextManager
from evaluator import Evaluator
from generator import Generator
from git_automation import GitAutomation
from handoff import RunDir
from llm_client import LLMClient, make_client, PLANNER, GENERATOR, EVALUATOR, AgentConfig
from planner import Planner

logger = structlog.get_logger()

MAX_ITERATIONS = 10
AGENT_TIMEOUT = 600  # 10 minutes for any single agent call
LOOP_TIMEOUT = 3600  # 1 hour total for gen↔eval loop


class Orchestrator:
    """Drives the Planner → Generator ↔ Evaluator topology."""

    def __init__(self, repo_root: Path, runs_root: Path) -> None:
        self.repo_root = repo_root
        self.runs_root = runs_root
        self.ctx_mgr = ContextManager()
        self.git = GitAutomation(repo_root)
        # LLM clients created lazily to validate API keys at start
        self._clients: dict[str, LLMClient] = {}

    def _get_client(self, agent: str) -> LLMClient:
        if agent not in self._clients:
            self._clients[agent] = make_client(agent)
        return self._clients[agent]

    # ---- Build mode ----

    def run_build(self, brief: str) -> dict:
        """Full build pipeline. Returns summary dict."""
        contract = self._phase_plan_build(brief)
        run_dir = RunDir(self.runs_root, contract.run_id)
        contract = run_dir.read_contract()  # re-read what planner wrote
        result = self._phase_gen_eval_loop(contract, run_dir)
        if result.get("passed"):
            self._phase_git(contract, run_dir)
        return result

    # ---- Bugfix mode ----

    def run_bugfix(self, bug: BugReport) -> dict:
        """Full bugfix pipeline. Returns summary dict."""
        contract = self._phase_plan_bugfix(bug)
        run_dir = RunDir(self.runs_root, contract.run_id)
        contract = run_dir.read_contract()
        result = self._phase_gen_eval_loop(contract, run_dir)
        if result.get("passed"):
            self._phase_git(contract, run_dir)
        return result

    # ---- Smoke test ----

    def run_smoke(self) -> dict:
        """Full smoke-test pipeline. Returns summary dict."""
        sandbox_readme = self.repo_root / "code_harness" / "sandbox" / "README.md"
        contract = self._phase_plan_smoke(sandbox_readme)
        run_dir = RunDir(self.runs_root, contract.run_id)
        contract = run_dir.read_contract()
        result = self._phase_gen_eval_loop(contract, run_dir)
        if result.get("passed"):
            # Revert the sandbox diff (smoke test must not leave real changes)
            self.git.revert_all()
            result["diff_reverted"] = True
            # Verify revert was clean
            if not self.git.ensure_clean():
                logger.error("smoke_revert_unclean")
                result["diff_reverted"] = False
        return result

    # ---- Internal phases ----

    def _phase_plan_build(self, brief: str) -> Contract:
        logger.info("phase_plan_build_start")
        llm = self._get_client(PLANNER)
        planner = Planner(llm, self.ctx_mgr)
        run_dir = RunDir(self.runs_root, f"plan-{_ts()}")
        contract = planner.plan_build(brief, run_dir)
        logger.info("phase_plan_build_done", run_id=contract.run_id)
        return contract

    def _phase_plan_bugfix(self, bug: BugReport) -> Contract:
        logger.info("phase_plan_bugfix_start", title=bug.title)
        llm = self._get_client(PLANNER)
        planner = Planner(llm, self.ctx_mgr)
        run_dir = RunDir(self.runs_root, f"plan-{_ts()}")
        contract = planner.plan_bugfix(bug, run_dir)
        logger.info("phase_plan_bugfix_done", run_id=contract.run_id)
        return contract

    def _phase_plan_smoke(self, sandbox_readme: Path) -> Contract:
        logger.info("phase_smoke_start")
        # Smoke test uses a pre-built contract, no LLM call needed
        contract = build_smoke_contract(sandbox_readme)
        run_dir = RunDir(self.runs_root, contract.run_id)
        run_dir.write_contract(contract)
        logger.info("phase_smoke_contract", run_id=contract.run_id)
        return contract

    def _phase_gen_eval_loop(self, contract: Contract, run_dir: RunDir) -> dict:
        """Run the Generator ↔ Evaluator loop. Returns result dict."""
        gen_llm = self._get_client(GENERATOR)
        eval_llm = self._get_client(EVALUATOR)
        generator = Generator(gen_llm, self.ctx_mgr, self.repo_root)
        evaluator = Evaluator(eval_llm, self.ctx_mgr)

        loop_start = time.time()
        for iteration in range(1, MAX_ITERATIONS + 1):
            if time.time() - loop_start > LOOP_TIMEOUT:
                logger.error("loop_timeout", iteration=iteration)
                run_dir.write_failed({"reason": "Loop timeout", "iteration": iteration})
                return {"passed": False, "reason": "timeout", "iteration": iteration}

            logger.info("gen_eval_iteration", iteration=iteration, run_id=contract.run_id)

            # Generator produces diff
            try:
                diff = generator.generate(contract, run_dir, iteration)
            except Exception as exc:
                logger.error("generator_failed", error=str(exc))
                run_dir.write_failed({"reason": f"Generator failed: {exc}", "iteration": iteration})
                return {"passed": False, "reason": str(exc), "iteration": iteration}

            if not diff.strip():
                logger.error("generator_empty_diff", iteration=iteration)
                run_dir.write_failed({"reason": "Generator produced empty diff", "iteration": iteration})
                return {"passed": False, "reason": "empty diff", "iteration": iteration}

            # Evaluator reviews
            try:
                review = evaluator.evaluate(contract, diff, run_dir, iteration)
            except Exception as exc:
                logger.error("evaluator_failed", error=str(exc))
                run_dir.write_failed({"reason": f"Evaluator failed: {exc}", "iteration": iteration})
                return {"passed": False, "reason": str(exc), "iteration": iteration}

            if review.get("decision") == "PASS":
                logger.info("gen_eval_passed", iteration=iteration, run_id=contract.run_id)
                return {
                    "passed": True,
                    "run_id": contract.run_id,
                    "iteration": iteration,
                    "review": review,
                }

            logger.info("gen_eval_revise", iteration=iteration, run_id=contract.run_id)

        # Exhausted all iterations
        run_dir.write_failed({"reason": f"Max iterations ({MAX_ITERATIONS}) reached", "iteration": MAX_ITERATIONS})
        logger.error("loop_exhausted", max_iter=MAX_ITERATIONS, run_id=contract.run_id)
        return {"passed": False, "reason": "max iterations", "run_id": contract.run_id}

    def _phase_git(self, contract: Contract, run_dir: RunDir) -> dict:
        """Apply final diff, commit, push, create PR draft."""
        # Get the last (passed) diff
        diffs = run_dir.list_diffs()
        if not diffs:
            return {"pr_url": "", "error": "no diffs found"}

        final_diff = run_dir.read_diff(diffs[-1])
        branch = self.git.create_branch(contract.run_id)
        commit = self.git.apply_and_commit(contract.run_id, final_diff, contract.title)
        if not commit:
            self.git.revert_all()
            return {"pr_url": "", "error": "commit failed"}

        self.git.push_branch(branch)
        pr_url = self.git.create_pr_draft(
            branch=branch,
            title=contract.title,
            body=self._pr_body(contract, run_dir),
        )

        # Return to original branch
        self.git.revert_all()
        self.git._run("checkout", self.git.ensure_main())

        return {"pr_url": pr_url, "branch": branch, "commit": commit}

    def _pr_body(self, contract: Contract, run_dir: RunDir) -> str:
        import json
        body = f"## Description\n\n{contract.description}\n\n"
        body += f"## Run ID\n`{contract.run_id}`\n\n"
        body += "## Acceptance Criteria\n"
        for ac in contract.acceptance_criteria:
            body += f"- [{ac.id}] {ac.description}\n"
        if run_dir.has_passed():
            passed = run_dir.read_passed()
            body += f"\n## Evaluator Report\n```json\n{json.dumps(passed, indent=2)}\n```\n"
        return body

    # ---- Communication path verification (for smoke test) ----

    def verify_comms(self, run_dir: RunDir) -> dict:
        """Verify that Evaluator ↔ Planner communication was only at the
        two allowed moments. Used primarily by smoke test."""
        issues = []
        # Check: contract.json exists (planner→eval at start)
        if not (run_dir.path / "contract.json").exists():
            issues.append("Missing contract.json — Planner never dispatched to Evaluator")
        # Check: PASSED.json or FAILED.json exists (eval→planner at end)
        has_passed = run_dir.has_passed()
        has_failed = (run_dir.path / "FAILED.json").exists()
        if not has_passed and not has_failed:
            issues.append("Neither PASSED.json nor FAILED.json — Evaluator never reported back")
        # Count review iterations
        reviews = run_dir.list_reviews()
        diffs = run_dir.list_diffs()
        # Each review should have a corresponding diff
        if len(reviews) != len(diffs) and not has_passed:
            issues.append(f"Mismatch: {len(diffs)} diffs but {len(reviews)} reviews")

        return {"valid": len(issues) == 0, "issues": issues, "reviews": len(reviews), "diffs": len(diffs)}

    def close(self) -> None:
        for client in self._clients.values():
            client.close()


def _ts() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
