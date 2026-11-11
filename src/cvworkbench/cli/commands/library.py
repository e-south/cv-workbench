"""
--------------------------------------------------------------------------------
cv-workbench
<repo-root>/src/cvworkbench/cli/commands/library.py

Adapts explicit library inspection, reviewed promotion, and location registration.

Module Author(s): Eric J. South
--------------------------------------------------------------------------------
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from cvworkbench.cli.helpers import configure_output_mode
from cvworkbench.cli.output import print_summary
from cvworkbench.config import resolve_documents_root
from cvworkbench.ops.documents.location import LocationPlan
from cvworkbench.ops.documents.promotion import apply_promotion, plan_promotion
from cvworkbench.ops.documents.records import DocumentError, read_json, regular_path
from cvworkbench.ops.documents.relocation import apply_relocation, plan_relocation
from cvworkbench.storage import AtomicWriteError
from cvworkbench.workspace.documents import inspect_documents

documents_app = typer.Typer(no_args_is_help=True)


@documents_app.command("relocation")
def documents_relocation(
    root: Annotated[
        Path, typer.Option("--root", help="Old library for preview; moved library for registration")
    ],
    target: Annotated[
        Path | None, typer.Option("--target", help="Absent destination for preview")
    ] = None,
    path_move: Annotated[
        list[str] | None,
        typer.Option("--path-move", help="Explicit working/old=working/new directory mapping"),
    ] = None,
    plan_file: Annotated[
        Path | None,
        typer.Option("--plan", help="Saved JSON preview output after the caller moves files"),
    ] = None,
    apply: Annotated[bool, typer.Option("--apply")] = False,
    reviewed_sha256: Annotated[str | None, typer.Option("--reviewed-sha256")] = None,
    plain: Annotated[bool, typer.Option("--plain")] = False,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Preview a location binding or register an exact, separately performed move."""
    configure_output_mode(plain, json_output)
    try:
        if plan_file is None:
            if target is None or apply or reviewed_sha256 is not None:
                raise DocumentError(
                    "Preview requires --target; registration requires --plan, --apply and --reviewed-sha256"
                )
            pairs = [value.split("=", 1) for value in (path_move or [])]
            if any(len(pair) != 2 for pair in pairs) or len({pair[0] for pair in pairs}) != len(
                pairs
            ):
                raise DocumentError("Path moves require distinct old=new directory pairs")
            plan = plan_relocation(root=root, target=target, path_moves=dict(pairs))
            location = None
        else:
            if target is not None or path_move or not apply or reviewed_sha256 is None:
                raise DocumentError(
                    "Registration requires --plan, --apply and --reviewed-sha256 without new target/path mappings"
                )
            preview = read_json(regular_path(plan_file).read_bytes())
            plan = LocationPlan.model_validate(preview.get("plan"))
            if preview.get("plan_sha256") != plan.sha256:
                raise DocumentError("Saved relocation preview differs from its hash")
            location = apply_relocation(plan, root=root, reviewed_sha256=reviewed_sha256)
        result = {
            "schema_version": 1,
            "command": "documents.relocation",
            "status": "registered" if location else "planned",
            "plan_sha256": plan.sha256,
            "plan": plan.model_dump(),
            "location_record": str(location) if location else None,
        }
    except (OSError, ValueError, AtomicWriteError) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(1) from exc
    if json_output:
        typer.echo(json.dumps(result, indent=2))
    else:
        print_summary(
            "documents.relocation",
            [
                ("status", result["status"]),
                ("plan_sha256", plan.sha256),
                ("target", plan.target_root),
            ],
        )


@documents_app.command("list")
def documents_list(
    root: Annotated[
        Path | None, typer.Option("--root", help="Explicit private document library")
    ] = None,
    path: Annotated[
        list[Path] | None, typer.Option("--path", help="Limit inspection to these library paths")
    ] = None,
    config: Annotated[Path | None, typer.Option("--config")] = None,
    plain: Annotated[bool, typer.Option("--plain")] = False,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """List current and working files; manual documents need no native project."""
    configure_output_mode(plain, json_output)
    try:
        result = inspect_documents(root=root, config_path=config, paths=path)
    except (OSError, ValueError) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(1) from exc
    if json_output:
        typer.echo(json.dumps({"command": "documents.list", "documents": result}, indent=2))
    else:
        print_summary(
            "documents.list",
            [("root", result["root"])]
            + [(item["state"], item["path"]) for item in result["items"]]
            + [("issue", issue) for issue in result["issues"]],
        )
    if result["issues"]:
        raise typer.Exit(2)


@documents_app.command("promote")
def documents_promote(
    request: Annotated[
        Path, typer.Option("--request", help="Explicit JSON source/destination request")
    ],
    root: Annotated[Path | None, typer.Option("--root")] = None,
    config: Annotated[Path | None, typer.Option("--config")] = None,
    apply: Annotated[bool, typer.Option("--apply", help="Apply the reviewed plan")] = False,
    reviewed_sha256: Annotated[str | None, typer.Option("--reviewed-sha256")] = None,
    plain: Annotated[bool, typer.Option("--plain")] = False,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Preview by default; preserve predecessors and receipt an exact local promotion."""
    configure_output_mode(plain, json_output)
    try:
        selected = root or (resolve_documents_root(config) if config else None)
        if selected is None:
            raise DocumentError("Choose --root or configure documents.root")
        if apply != (reviewed_sha256 is not None):
            raise DocumentError("--apply requires --reviewed-sha256 from the inspected plan")
        plan = plan_promotion(request_path=request, root=selected)
        receipt = apply_promotion(plan, reviewed_sha256=reviewed_sha256) if apply else None
        result = {
            "command": "documents.promote",
            "status": "promoted" if receipt else "planned",
            "plan_sha256": plan.sha256,
            "plan": plan.payload,
            "receipt": str(receipt) if receipt else None,
        }
    except (OSError, ValueError, AtomicWriteError) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(1) from exc
    if json_output:
        typer.echo(json.dumps(result, indent=2))
    else:
        print_summary(
            "documents.promote",
            [("status", result["status"]), ("plan_sha256", plan.sha256)]
            + [
                ("file", f"{item['source']} -> {item['destination']}")
                for item in plan.payload["files"]
            ]
            + ([("receipt", str(receipt))] if receipt else []),
        )
