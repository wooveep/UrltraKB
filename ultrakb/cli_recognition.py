"""JSON adapters for explicit PDF recognition and independent CPU setup."""

import json
from dataclasses import asdict
from pathlib import Path

import click

from ultrakb.cli_shared import stored_kb_root


@click.group()
def recognition():
    """Inspect retained PDF evidence or explicitly continue a reviewed round."""


@recognition.command("preview")
@click.argument("source_id")
@click.option(
    "--action",
    type=click.Choice(
        [
            "continue_gaps",
            "switch_route",
            "resubmit_unknown",
            "reprocess_all",
            "downstream_only",
            "collect_assets",
            "reparse_local",
        ]
    ),
    default="continue_gaps",
)
@click.option("--request-id")
@click.pass_context
def preview(ctx, source_id, **options):
    from ultrakb.application.recognition_actions import preview_recognition

    try:
        result = preview_recognition(stored_kb_root(ctx), source_id, **options)
        click.echo(result.model_dump_json(indent=2))
    except (OSError, ValueError, KeyError) as exc:
        raise click.ClickException(str(exc)) from exc


@recognition.command("continue")
@click.argument("preview_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.pass_context
def proceed(ctx, preview_json):
    """Execute the fixed preview saved from recognition preview."""
    from ultrakb.application.recognition_actions import RecognitionPreview, continue_recognition

    try:
        intent = RecognitionPreview.model_validate_json(preview_json.read_bytes())
        result = continue_recognition(stored_kb_root(ctx), intent)
        click.echo(json.dumps(asdict(result), ensure_ascii=False, indent=2))
    except (OSError, ValueError, KeyError) as exc:
        raise click.ClickException(str(exc)) from exc


@recognition.command("read")
@click.argument("request_id")
@click.option("--diagnostics", is_flag=True, help="Inspect bounded saved work and budget facts.")
@click.pass_context
def read(ctx, request_id, diagnostics):
    from ultrakb.application.recognition_diagnostics import recognition_diagnostics
    from ultrakb.application.recognition_reading import recognition_status
    from ultrakb.recognition.store import RecognitionBusy

    try:
        operation = recognition_diagnostics if diagnostics else recognition_status
        click.echo(
            json.dumps(operation(stored_kb_root(ctx), request_id), ensure_ascii=False, indent=2)
        )
    except RecognitionBusy as exc:
        raise click.ClickException("Recognition is busy; refresh its local status later") from exc
    except (OSError, ValueError, KeyError) as exc:
        raise click.ClickException(str(exc)) from exc


@recognition.command("install-cpu")
@click.option("--python", "python_path", type=click.Path(exists=True, path_type=Path))
@click.option("--wheelhouse", type=click.Path(exists=True, file_okay=False, path_type=Path))
def install_cpu(python_path, wheelhouse):
    """Explicitly install the pinned optional CPU environment, independently of a KB."""
    from ultrakb.recognition.cpu_install import install_local_cpu

    try:
        root, manifest = install_local_cpu(
            python=str(python_path) if python_path else None, wheelhouse=wheelhouse
        )
        click.echo(json.dumps({"path": str(root), "profile": manifest["profile_id"]}))
    except (OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc


@recognition.command("cpu-status")
def cpu_status():
    from ultrakb.recognition.local import LocalOcrUnavailable, installed_profile

    try:
        root, profile = installed_profile()
        click.echo(
            json.dumps({"installed": True, "profile": profile["profile_id"], "path": str(root)})
        )
    except LocalOcrUnavailable:
        click.echo(json.dumps({"installed": False, "automatic_install": False}))


@recognition.command("import-cpu")
@click.argument("package", type=click.Path(exists=True, dir_okay=False, path_type=Path))
def import_cpu(package):
    """Import a prepared same-platform CPU distribution without network access."""
    from ultrakb.recognition.cpu_package import import_cpu_package

    try:
        root, profile = import_cpu_package(package)
        click.echo(json.dumps({"path": str(root), "profile_id": profile["profile_id"]}))
    except (OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc


@recognition.command("export-cpu")
@click.argument("destination", type=click.Path(path_type=Path))
def export_cpu(destination):
    from ultrakb.recognition.cpu_package import export_cpu_package

    try:
        click.echo(json.dumps(export_cpu_package(destination)))
    except (OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc


@recognition.command("cpu-self-check")
def cpu_self_check():
    from ultrakb.recognition.cpu_self_check import self_check

    try:
        click.echo(json.dumps(self_check(), ensure_ascii=False, indent=2))
    except (OSError, ValueError, TimeoutError) as exc:
        raise click.ClickException(str(exc)) from exc
