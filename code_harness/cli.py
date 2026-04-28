"""CLI entry point — build / bugfix / smoke-test commands (TH.11)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import click

from contract import BugReport, Severity
from orchestrator import Orchestrator

REPO_ROOT = Path(__file__).resolve().parent.parent
RUNS_ROOT = Path(__file__).resolve().parent / "runs"


@click.group()
def cli() -> None:
    """Code Harness — build-time agent triad for job-bot development."""


@cli.command()
@click.option("--brief", "-b", required=True, type=click.Path(exists=True), help="Path to brief markdown file")
def build(brief: str) -> None:
    """Run the build pipeline from a brief file."""
    brief_path = Path(brief)
    if not brief_path.exists():
        click.echo(f"Brief file not found: {brief}", err=True)
        sys.exit(1)

    brief_text = brief_path.read_text(encoding="utf-8")
    orch = Orchestrator(REPO_ROOT, RUNS_ROOT)
    try:
        result = orch.run_build(brief_text)
        _print_result(result)
    finally:
        orch.close()


@cli.command()
@click.option("--bug", "-b", required=True, type=click.Path(exists=True), help="Path to bug report JSON file")
def bugfix(bug: str) -> None:
    """Run the bugfix pipeline from a bug report file."""
    bug_path = Path(bug)
    if not bug_path.exists():
        click.echo(f"Bug report file not found: {bug}", err=True)
        sys.exit(1)

    try:
        data = json.loads(bug_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        click.echo(f"Invalid JSON in bug report: {e}", err=True)
        sys.exit(1)

    bug_report = BugReport(**data)
    orch = Orchestrator(REPO_ROOT, RUNS_ROOT)
    try:
        result = orch.run_bugfix(bug_report)
        _print_result(result)
    finally:
        orch.close()


@cli.command()
def smoke_test() -> None:
    """Run the smoke test (sandbox task)."""
    orch = Orchestrator(REPO_ROOT, RUNS_ROOT)
    try:
        result = orch.run_smoke()
        _print_result(result)
    finally:
        orch.close()


def _print_result(result: dict) -> None:
    if result.get("passed"):
        click.echo(f"\nPASSED  run_id={result.get('run_id')}  iteration={result.get('iteration')}")
        review = result.get("review", {})
        scores = review.get("scores", {})
        for dim, s in scores.items():
            click.echo(f"  {dim}: {s.get('score', '?')}")
        if result.get("diff_reverted"):
            click.echo("  diff: reverted (smoke test)")
    else:
        click.echo(f"\nFAILED  reason={result.get('reason')}  run_id={result.get('run_id')}")


if __name__ == "__main__":
    cli()
