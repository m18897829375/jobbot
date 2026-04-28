"""Structured Handoff file protocol — atomic artifact read/write (TH.3)."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

import structlog

from contract import Contract

logger = structlog.get_logger()


class RunDir:
    """Manages a single run directory at runs/<run_id>/."""

    def __init__(self, root: Path, run_id: str) -> None:
        self.path = root / run_id
        self.path.mkdir(parents=True, exist_ok=True)

    def _atomic_write(self, filename: str, content: str | bytes) -> Path:
        target = self.path / filename
        fd, tmp = tempfile.mkstemp(dir=str(self.path), prefix=f".{filename}.")
        try:
            if isinstance(content, bytes):
                os.write(fd, content)
            else:
                os.write(fd, content.encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, str(target))
        logger.debug("atomic_write", target=str(target))
        return target

    def _read(self, filename: str) -> str:
        return (self.path / filename).read_text(encoding="utf-8")

    def _read_json(self, filename: str) -> Any:
        return json.loads(self._read(filename))

    def _exists(self, filename: str) -> bool:
        return (self.path / filename).exists()

    # ---- Named artifact operations ----

    def write_contract(self, contract: Contract) -> Path:
        return self._atomic_write("contract.json", contract.model_dump_json(indent=2))

    def read_contract(self) -> Contract:
        return Contract.model_validate(self._read_json("contract.json"))

    def write_diff(self, iteration: int, patch: str) -> Path:
        return self._atomic_write(f"diff_v{iteration}.patch", patch)

    def read_diff(self, iteration: int) -> str:
        return self._read(f"diff_v{iteration}.patch")

    def write_review(self, iteration: int, review: dict[str, Any]) -> Path:
        return self._atomic_write(f"review_v{iteration}.json", json.dumps(review, indent=2))

    def read_review(self, iteration: int) -> dict[str, Any]:
        return self._read_json(f"review_v{iteration}.json")

    def write_passed(self, report: dict[str, Any]) -> Path:
        return self._atomic_write("PASSED.json", json.dumps(report, indent=2))

    def read_passed(self) -> dict[str, Any]:
        return self._read_json("PASSED.json")

    def has_passed(self) -> bool:
        return self._exists("PASSED.json")

    def write_failed(self, reason: dict[str, Any]) -> Path:
        return self._atomic_write("FAILED.json", json.dumps(reason, indent=2))

    def list_diffs(self) -> list[int]:
        """Return sorted list of diff iteration numbers present."""
        diffs = []
        for f in self.path.glob("diff_v*.patch"):
            stem = f.stem  # diff_v1
            try:
                num = int(stem.replace("diff_v", ""))
                diffs.append(num)
            except ValueError:
                pass
        return sorted(diffs)

    def list_reviews(self) -> list[int]:
        """Return sorted list of review iteration numbers present."""
        reviews = []
        for f in self.path.glob("review_v*.json"):
            stem = f.stem
            try:
                num = int(stem.replace("review_v", ""))
                reviews.append(num)
            except ValueError:
                pass
        return sorted(reviews)
