"""Git automation — branch, commit, push, PR draft (TH.9).

Creates a `harness/<run_id>` branch, applies diffs, commits, pushes,
and opens a PR draft. Never auto-merges.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import structlog

logger = structlog.get_logger()


class GitAutomation:
    """Wraps git operations for harness-produced changes."""

    def __init__(self, repo_root: Path) -> None:
        self.repo_root = repo_root
        self._check_git()

    def _check_git(self) -> None:
        if not (self.repo_root / ".git").exists():
            raise RuntimeError(f"Not a git repository: {self.repo_root}")

    def _run(self, *args: str, cwd: str | None = None) -> str:
        cwd = cwd or str(self.repo_root)
        try:
            result = subprocess.run(
                ["git"] + list(args),
                cwd=cwd,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            if result.returncode != 0:
                logger.warning("git_cmd_failed", args=list(args), stderr=result.stderr.strip())
            return result.stdout.strip()
        except subprocess.TimeoutExpired:
            logger.error("git_cmd_timeout", args=list(args))
            return ""

    def ensure_clean(self) -> bool:
        """Check working tree is clean."""
        out = self._run("status", "--porcelain")
        return out == ""

    def ensure_main(self) -> str:
        """Determine the base branch name (main or master)."""
        branches = self._run("branch")
        for name in ("main", "master"):
            if name in branches:
                return name
        return "main"

    def create_branch(self, run_id: str) -> str:
        """Create and checkout harness/<run_id> from the current branch."""
        branch = f"harness/{run_id}"
        base = self.ensure_main()
        self._run("checkout", base)
        # Remove branch if it already exists (clean start)
        self._run("branch", "-D", branch)
        self._run("checkout", "-b", branch)
        logger.info("branch_created", branch=branch, base=base)
        return branch

    def apply_and_commit(self, run_id: str, diff_text: str, title: str) -> str:
        """Apply a diff and commit it. Returns the commit hash."""
        import tempfile
        import os

        # Write diff to temp file and apply
        fd, tmp = tempfile.mkstemp(suffix=".patch", prefix=f"harness_{run_id}_")
        try:
            os.write(fd, diff_text.encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)

        try:
            result = subprocess.run(
                ["git", "apply", "--check", tmp],
                cwd=str(self.repo_root),
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if result.returncode != 0:
                logger.error("diff_check_failed", stderr=result.stderr.strip())
                return ""

            subprocess.run(
                ["git", "apply", tmp],
                cwd=str(self.repo_root),
                capture_output=True,
                text=True,
                timeout=30,
                check=True,
            )
        finally:
            os.unlink(tmp)

        # Stage and commit
        self._run("add", "-A")
        msg = f"{title}\n\nRun: {run_id}\n"
        commit = self._run("commit", "-m", msg)
        logger.info("diff_committed", title=title)
        return commit

    def push_branch(self, branch: str) -> bool:
        """Push branch to remote. Returns True on success."""
        out = self._run("push", "-u", "origin", branch)
        if "error" in out.lower():
            logger.error("push_failed", branch=branch, output=out)
            return False
        logger.info("branch_pushed", branch=branch)
        return True

    def create_pr_draft(
        self,
        branch: str,
        title: str,
        body: str,
        base: str | None = None,
    ) -> str:
        """Create a draft PR via gh CLI. Returns the PR URL."""
        base = base or self.ensure_main()
        try:
            result = subprocess.run(
                [
                    "gh", "pr", "create",
                    "--base", base,
                    "--head", branch,
                    "--title", title,
                    "--body", body,
                    "--draft",
                ],
                cwd=str(self.repo_root),
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            if result.returncode == 0:
                url = result.stdout.strip()
                logger.info("pr_created", url=url)
                return url
            else:
                logger.warning("pr_create_failed", stderr=result.stderr.strip())
                return ""
        except FileNotFoundError:
            logger.warning("gh_cli_not_found")
            return ""

    def current_branch(self) -> str:
        return self._run("rev-parse", "--abbrev-ref", "HEAD")

    def revert_all(self) -> None:
        """Revert all uncommitted changes and go back to main."""
        self._run("checkout", "--", ".")
        self._run("clean", "-fd")
        base = self.ensure_main()
        self._run("checkout", base)
