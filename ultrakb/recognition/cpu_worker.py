"""Standalone optional CPU worker: no UltraKB, network, downloads or child processes.

Executed with the isolated interpreter. The process itself owns the device slot
until it exits, including after an application crash. A supervisor owns its tree.
"""

import hashlib
import json
import os
import sys
import time
from contextlib import contextmanager
from pathlib import Path


def deny_external_work(event, args):
    if event in {
        "socket.connect",
        "socket.getaddrinfo",
        "subprocess.Popen",
        "os.fork",
        "os.posix_spawn",
    }:
        raise PermissionError("The CPU OCR worker cannot use network or spawn processes")


@contextmanager
def device_slot(path, timeout):
    with Path(path).open("a+b") as slot:
        if os.name == "nt":
            import msvcrt

            slot.write(b"0")
            slot.flush()

            def acquire():
                slot.seek(0)
                msvcrt.locking(slot.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            def acquire():
                fcntl.flock(slot, fcntl.LOCK_EX | fcntl.LOCK_NB)

        until = time.monotonic() + timeout
        while True:
            try:
                acquire()
                break
            except OSError:
                if time.monotonic() >= until:
                    raise TimeoutError("awaiting_worker_cleanup")
                time.sleep(0.05)
        yield
        # The OS releases this exact open-file ownership after process termination.


def main():
    request = json.loads(Path(sys.argv[1]).read_text("utf-8"))
    sys.addaudithook(deny_external_work)
    with device_slot(request["device_slot"], request["timeout"]):
        for name, expected in request["artifacts"].items():
            path = Path(request["root"]) / name
            if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                raise ValueError("Installed OCR artifact changed")
        application_artifacts, application_sources = {}, {}
        for name in ("cpu_worker.py", "cpu_spacing.py", "cpu_case.py"):
            path = Path(__file__).with_name(name)
            payload = path.read_bytes()
            actual = hashlib.sha256(payload).hexdigest()
            if path.is_symlink() or actual != request["application_artifacts"][name]:
                raise ValueError("CPU application source differs from its captured generation")
            application_artifacts[name] = actual
            application_sources[name] = payload
        # Execute exactly the verified source, never an ordinary import's cached bytecode.
        spacing_namespace = {
            "__name__": "_ultrakb_cpu_spacing",
            "__file__": str(Path(__file__).with_name("cpu_spacing.py")),
        }
        exec(
            compile(application_sources["cpu_spacing.py"], spacing_namespace["__file__"], "exec"),
            spacing_namespace,
        )
        SPACING_POLICY = spacing_namespace["SPACING_POLICY"]
        CpuWordSpacing = spacing_namespace["CpuWordSpacing"]
        case_namespace = {
            "__name__": "_ultrakb_cpu_case",
            "__file__": str(Path(__file__).with_name("cpu_case.py")),
        }
        exec(
            compile(application_sources["cpu_case.py"], case_namespace["__file__"], "exec"),
            case_namespace,
        )
        LETTER_CASE_POLICY = case_namespace["LETTER_CASE_POLICY"]
        CpuLetterCase = case_namespace["CpuLetterCase"]

        if request["whitespace_policy"] != SPACING_POLICY:
            raise ValueError("CPU whitespace policy changed")
        if request["letter_case_policy"] != LETTER_CASE_POLICY:
            raise ValueError("CPU letter-case policy changed")
        started = time.monotonic()
        import importlib.metadata

        if importlib.metadata.version("rapidocr") != "3.4.0" or (
            importlib.metadata.version("onnxruntime") != "1.23.2"
        ):
            raise ValueError("CPU OCR runtime version changed")
        from rapidocr import RapidOCR

        engine = RapidOCR(params=request["parameters"])
        spacing = CpuWordSpacing(
            engine, request["whitespace_policy"], letter_case=CpuLetterCase(LETTER_CASE_POLICY)
        )
        initialized = time.monotonic()
        result = engine(Path(request["input"]))
        lines = []
        if result.txts is not None:
            for index, text in enumerate(result.txts):
                readable, witness = spacing.line(index, text)
                readable, case_witness = spacing.case_line(index, text, readable)
                line = {
                    "text": readable,
                    "model_text": text,
                    "whitespace": witness,
                    "character_case": case_witness,
                }
                if result.scores is not None:
                    line["score"] = float(result.scores[index])
                    line["score_semantics"] = (
                        "RapidOCR original recognition confidence; "
                        "whitespace and letter-case changes have separate pixel/CTC witnesses"
                    )
                if result.boxes is not None:
                    line["polygon"] = result.boxes[index].tolist()
                    line["coordinate_space"] = "input_pixels"
                lines.append(line)
        response = {
            "attempt_token": request["attempt_token"],
            "worker_pid": os.getpid(),
            "transport": "local_worker",
            "engine": "rapidocr",
            "version": "3.4.0",
            "text": "\n".join(line["text"] for line in lines),
            "model_text": "\n".join(line["model_text"] for line in lines),
            "lines": lines,
            "application_artifacts": application_artifacts,
            "whitespace_policy": SPACING_POLICY,
            "letter_case_policy": LETTER_CASE_POLICY,
            "initialization_seconds": initialized - started,
            "inference_seconds": time.monotonic() - initialized,
            "completed_input_digest": hashlib.sha256(
                Path(request["input"]).read_bytes()
            ).hexdigest(),
        }
        if os.name != "nt":
            import resource

            response["max_rss"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            response["max_rss_unit"] = "bytes" if sys.platform == "darwin" else "KiB"
        encoded = json.dumps(response, ensure_ascii=False).encode()
        if len(encoded) > request["max_output_bytes"]:
            raise ValueError("CPU OCR response exceeds output limit")
        Path(request["output"]).write_bytes(encoded)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
