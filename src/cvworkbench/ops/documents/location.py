"""
--------------------------------------------------------------------------------
cv-workbench
<repo-root>/src/cvworkbench/ops/documents/location.py

Validates explicit location bindings without rewriting historical promotion plans.

Module Author(s): Eric J. South
--------------------------------------------------------------------------------
"""

from pathlib import Path
from typing import Literal

from pydantic import field_validator, model_validator

from cvworkbench.ops.documents.records import (
    Digest,
    DocumentError,
    Model,
    Text,
    digest,
    encode,
    read_json,
    regular_path,
)

LOCATION = "records/library-location.json"


def absolute(value: str) -> str:
    path = Path(value)
    if not path.is_absolute() or str(path) != value or ".." in path.parts:
        raise ValueError("Library locations require canonical absolute paths")
    return value


class ReceiptLocation(Model):
    sha256: Digest
    root: Text

    _root = field_validator("root")(absolute)


class LocationPlan(Model):
    schema_version: Literal[1]
    source_root: Text
    target_root: Text
    path_moves: dict[str, str]
    receipts: dict[str, ReceiptLocation]
    artifacts: dict[str, Digest]
    previous_location_sha256: Digest | None

    @field_validator("schema_version", mode="before")
    @classmethod
    def version(cls, value):
        if type(value) is not int or value != 1:
            raise ValueError("Location schema_version must be integer 1")
        return value

    _roots = field_validator("source_root", "target_root")(absolute)

    @model_validator(mode="after")
    def boundaries(self):
        target = Path(self.target_root)
        source = Path(self.source_root)
        if target.is_relative_to(source) or source.is_relative_to(target):
            raise ValueError("Relocation roots must be distinct and must not contain each other")
        for old, new in self.path_moves.items():
            absolute(old)
            absolute(new)
            if not Path(new).is_relative_to(target):
                raise ValueError("Relocated paths must remain beneath the target library")
        for relative in [*self.receipts, *self.artifacts]:
            path = Path(relative)
            if (
                path.is_absolute()
                or str(path) != relative
                or ".." in path.parts
                or len(path.parts) < 2
            ):
                raise ValueError(
                    "Relocation entries must name files beneath canonical relative areas"
                )
        if any(not name.startswith("records/promotions/") for name in self.receipts):
            raise ValueError("Relocation receipt entries must identify promotion records")
        if any(Path(name).parts[0] not in {"current", "archive"} for name in self.artifacts):
            raise ValueError("Relocation artifacts must identify current or archived files")
        return self

    @property
    def sha256(self):
        return digest(encode(self.model_dump()))


class LocationRecord(Model):
    schema_version: Literal[1]
    plan: LocationPlan
    plan_sha256: Digest
    applied_at: Text


def load_history(root: Path, *, expected_root: Path | None = None) -> tuple[LocationRecord, ...]:
    """Return validated moves in chronological order, including archived predecessors."""
    path = regular_path(root / LOCATION, missing=True)
    if not path.exists():
        return ()
    history: list[LocationRecord] = []
    target = str(expected_root or root)
    content = path.read_bytes()
    try:
        while True:
            record = LocationRecord.model_validate(read_json(content))
            plan = record.plan
            if plan.sha256 != record.plan_sha256 or plan.target_root != target:
                raise ValueError("Location record identity differs")
            for relative, expected in plan.receipts.items():
                if history:
                    if history[-1].plan.receipts.get(relative) != expected:
                        raise ValueError("Relocated receipt history differs")
                elif digest(regular_path(root / relative).read_bytes()) != expected.sha256:
                    raise ValueError("Relocated receipt changed")
            history.append(record)
            previous = plan.previous_location_sha256
            if previous is None:
                break
            content = regular_path(root / f"records/relocations/{previous}.json").read_bytes()
            if digest(content) != previous:
                raise ValueError("Archived location record changed")
            target = plan.source_root
    except (ValueError, KeyError, TypeError) as exc:
        raise DocumentError(
            "Invalid library location history or changed relocated receipt"
        ) from exc
    return tuple(reversed(history))


def project_path(value: str, moves: dict[str, str]) -> Path:
    path = Path(value)
    for old in sorted(moves, key=lambda key: len(Path(key).parts), reverse=True):
        if path.is_relative_to(Path(old)):
            return Path(moves[old]) / path.relative_to(old)
    return path


def resolve_recorded_path(
    history: tuple[LocationRecord, ...], receipt_path: str, value: str
) -> Path:
    """A reused directory can refer to different sources in different receipts."""
    path = Path(value)
    for record in history:
        plan = record.plan
        if receipt_path in plan.receipts and path.is_relative_to(plan.source_root):
            path = project_path(str(path), plan.path_moves)
    return path.resolve()
