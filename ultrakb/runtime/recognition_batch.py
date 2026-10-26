"""Keep a batch's native visibility lease in its parent until children are reaped."""

from dataclasses import replace
from pathlib import Path

from ultrakb.runtime.records import TERMINAL
from ultrakb.runtime.requests import ContinueRecognition, ImportFile, ImportUrl


def prepare_batch(task, update):
    if task.recognition_batch is not None or len(task.requests) < 2:
        return True
    if not any(
        isinstance(r, (ImportUrl, ContinueRecognition))
        or isinstance(r, ImportFile)
        and Path(r.source).suffix.lower() == ".pdf"
        for r in task.requests
    ):
        return True
    from ultrakb.application.recognition_batch import RecognitionBatch
    from ultrakb.lifecycle import expected_generation

    try:
        with expected_generation(Path(task.view.kb_dir), task.identities[0].generation):
            task.recognition_batch = RecognitionBatch(Path(task.view.kb_dir), task.view.id)
    except Exception:
        update(task, state="blocked", stage="blocked", error="Recognition batch could not start")
        return False
    return True


def finish_batch(task):
    if task.recognition_batch is None or task.view.state not in TERMINAL:
        return
    if not task.view.processes_reaped:
        return
    try:
        task.recognition_batch.close()
    except Exception:
        task.view = replace(
            task.view,
            state="interrupted",
            stage="interrupted",
            error="Recognition batch closure could not be confirmed; reopen the knowledge base",
        )
    finally:
        task.recognition_batch = None
