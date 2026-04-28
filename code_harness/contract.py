"""Contract schema — build / bugfix / smoke three modes (TH.2)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field


class ContractMode(str, Enum):
    BUILD = "build"
    BUGFIX = "bugfix"
    SMOKE = "smoke"


class Severity(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class BugReport(BaseModel):
    """Structured bug report input for bugfix mode."""
    title: str
    severity: Severity
    repro_steps: list[str]
    expected: str
    actual: str
    related_files: list[str] = Field(default_factory=list)
    logs: str | None = None


class FailingTest(BaseModel):
    """A test case that must fail before the fix and pass after."""
    file_path: str
    description: str
    test_code: str


class AcceptanceCriterion(BaseModel):
    """A single acceptance criterion."""
    id: str
    description: str
    check_method: str  # "test" | "manual" | "lint" | "typecheck"


class Contract(BaseModel):
    """Planner-produced contract that drives Generator and Evaluator."""

    # Identity
    run_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    mode: ContractMode
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    # Task description
    title: str
    description: str

    # Target scope
    files_to_create: list[str] = Field(default_factory=list)
    files_to_modify: list[str] = Field(default_factory=list)
    reference_docs: list[str] = Field(default_factory=list)

    # For bugfix mode: structured bug report + required failing tests
    bug_report: BugReport | None = None
    failing_tests: list[FailingTest] = Field(default_factory=list)

    # Acceptance criteria (shared across all modes)
    acceptance_criteria: list[AcceptanceCriterion] = Field(default_factory=list)

    # Evaluator scoring rubric
    scoring_dimensions: list[str] = Field(
        default_factory=lambda: [
            "security",
            "error_handling",
            "boundary_conditions",
            "api_stability",
            "test_coverage",
            "code_style",
        ]
    )

    # Metadata
    extra: dict[str, Any] = Field(default_factory=dict)


# ---- Pre-built contracts ----

def build_smoke_contract(sandbox_readme: Path) -> Contract:
    """Return a pre-built contract for the smoke-test sandbox task."""
    return Contract(
        mode=ContractMode.SMOKE,
        title="Smoke Test — Sandbox README Annotation",
        description=(
            "Add a single HTML comment line at the top of sandbox/README.md: "
            "<!-- harness alive at <current ISO8601 timestamp> -->. "
            "This is the ONLY change allowed. No other files may be modified."
        ),
        files_to_modify=[str(sandbox_readme)],
        acceptance_criteria=[
            AcceptanceCriterion(
                id="AC1",
                description="sandbox/README.md top line is an HTML comment with ISO8601 timestamp",
                check_method="manual",
            ),
            AcceptanceCriterion(
                id="AC2",
                description="No other files are modified",
                check_method="manual",
            ),
            AcceptanceCriterion(
                id="AC3",
                description="git diff applies cleanly",
                check_method="manual",
            ),
            AcceptanceCriterion(
                id="AC4",
                description="Comment format matches <!-- harness alive at YYYY-MM-DDTHH:MM:SS+00:00 -->",
                check_method="manual",
            ),
        ],
        extra={"sandbox_readme": str(sandbox_readme)},
    )
