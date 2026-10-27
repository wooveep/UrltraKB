"""A lazily invoked local adapter; readiness never imports the OCR engine."""

import hashlib
import json
import os
import platform
import sys
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from ultrakb.locks import atomic_write_bytes, atomic_write_json
from ultrakb.office.processes import run_supervised

from .cpu_profile import ENGINE_VERSION, FONT_DIGEST, MODELS, PROFILE_ID, RUNTIME_VERSION
from .ocr import GenerationProfile, OcrOutput


class LocalOcrUnavailable(ValueError):
    """Explicit installation or repair is required; inference never downloads."""


def profile_root():
    from ultrakb import config

    return config.GLOBAL_CONFIG_DIR / "recognition" / PROFILE_ID


def installed_profile(root=None):
    root = Path(root) if root is not None else profile_root()
    path = root / "profile.json"
    try:
        manifest = json.loads(path.read_text("utf-8"))
        if (
            manifest["profile_id"] != PROFILE_ID
            or manifest["platform"] != sys.platform
            or manifest["machine"] != platform.machine().lower()
            or manifest["engine_version"] != ENGINE_VERSION
            or manifest["runtime_version"] != RUNTIME_VERSION
        ):
            raise LocalOcrUnavailable("The installed CPU profile does not match this platform")
        artifacts = manifest["artifacts"]
        for name, expected in {**MODELS, "font.otf": FONT_DIGEST}.items():
            logical = "models/" + name if name in MODELS else name
            if artifacts.get(logical) != expected:
                raise LocalOcrUnavailable("The CPU model/font identity is not the frozen profile")
        for name in (manifest["python"], *artifacts):
            candidate = root / name
            if not candidate.is_file() or not candidate.resolve().is_relative_to(root.resolve()):
                raise LocalOcrUnavailable(
                    "An installed OCR component is missing or outside the profile"
                )
        if sys.platform == "win32" and not manifest.get("launcher"):
            raise LocalOcrUnavailable("The CPU profile lacks its owned-process Windows launcher")
        return root, manifest
    except (OSError, ValueError, KeyError, TypeError) as error:
        if isinstance(error, LocalOcrUnavailable):
            raise
        raise LocalOcrUnavailable(
            "Local CPU OCR is not installed; install or import its fixed profile"
        ) from None


class LocalOCR:
    def __init__(self, root=None):
        from .cpu_case import LETTER_CASE_POLICY
        from .cpu_spacing import SPACING_POLICY

        self.root, self.manifest = installed_profile(root)
        self.application_artifacts = {
            name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
            for name in ("cpu_worker.py", "cpu_spacing.py", "cpu_case.py")
        }
        self.profile = GenerationProfile(
            backend="local_light",
            engine="rapidocr",
            engine_version=ENGINE_VERSION,
            model="PP-OCRv4-mobile",
            artifacts={
                **self.manifest["artifacts"],
                **{
                    "application/" + name: value
                    for name, value in self.application_artifacts.items()
                },
            },
            languages=("zh", "en"),
            profile_id=PROFILE_ID,
            parameters={
                "device": "CPU",
                "threads": 1,
                "runtime": RUNTIME_VERSION,
                "whitespace_policy": deepcopy(SPACING_POLICY),
                "letter_case_policy": deepcopy(LETTER_CASE_POLICY),
            },
        )

    def __call__(self, image, attempt):
        attempt.check_stop()
        from .cpu_profile import engine_parameters

        runtime = self.root
        slots = profile_root().parent / "device-locks"
        slots.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix="ultrakb-cpu-ocr-") as temporary:
            directory = Path(temporary)
            input_path, output = directory / "input.png", directory / "result.json"
            atomic_write_bytes(input_path, image.pixels)
            if hashlib.sha256(image.pixels).hexdigest() != image.digest:
                raise ValueError("OCR pixels do not match their admitted input")
            request = {
                "root": str(runtime),
                "input": str(input_path),
                "output": str(output),
                "timeout": max(0.01, min(60.0, attempt.remaining_seconds)),
                "max_output_bytes": 16 * 1024 * 1024,
                "artifacts": self.manifest["artifacts"],
                "parameters": engine_parameters(runtime / "models", runtime / "font.otf"),
                "device_slot": str(slots / "cpu.lock"),
                "attempt_token": attempt.attempt_id,
                "application_artifacts": self.application_artifacts,
                "whitespace_policy": self.profile.parameters["whitespace_policy"],
                "letter_case_policy": self.profile.parameters["letter_case_policy"],
            }
            worker_request = directory / "ocr-request.json"
            atomic_write_json(worker_request, request)
            request["command"] = [
                str(runtime / self.manifest["python"]),
                "-B",
                str(Path(__file__).with_name("cpu_worker.py")),
                str(worker_request),
            ]
            environment = {
                key: os.environ[key]
                for key in (
                    "PATH",
                    "SYSTEMROOT",
                    "WINDIR",
                    "TMP",
                    "TEMP",
                    "TMPDIR",
                    "LANG",
                )
                if key in os.environ
            }
            environment.update(
                PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1", OMP_NUM_THREADS="1"
            )
            run_supervised(
                runtime,
                self.manifest["python"],
                self.manifest.get("launcher"),
                directory,
                request,
                environment,
                attempt.check_stop,
            )
            attempt.check_stop()
            raw = output.read_bytes()
            value = json.loads(raw)
            if value["attempt_token"] != attempt.attempt_id or (
                value["completed_input_digest"] != image.digest
            ):
                raise ValueError("CPU OCR response belongs to another attempt or input")
            if (
                value.get("application_artifacts") != self.application_artifacts
                or (value.get("whitespace_policy") != self.profile.parameters["whitespace_policy"])
                or (
                    value.get("letter_case_policy") != self.profile.parameters["letter_case_policy"]
                )
            ):
                raise ValueError("CPU OCR response did not execute its captured application policy")
            from .local_structure import structural_gaps

            gaps = structural_gaps(value["lines"])
            return OcrOutput(
                text=value["text"],
                raw=raw,
                lines=tuple(value["lines"]),
                body_verified=not gaps,
                structural_gaps=gaps,
                profile=self.profile,
            )
