"""Optional local LibreOffice parser provider.

Detects an installed system ``soffice`` / ``libreoffice`` binary without
bundling LibreOffice inside the desktop package. When LibreOffice is missing,
disabled, times out, or fails to produce a valid PDF, raises an explicit
``RuntimeError`` so :class:`~ultrakb.parsing.registry.ParserRegistry` can
advance along the candidate chain and apply unified fallback diagnostics.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

from ultrakb.parsing.builtin_light import BuiltinLightParser
from ultrakb.parsing.contracts import (
    ParsedDocument,
    ParseOptions,
    ParserCapabilities,
    ParserConfig,
)

logger = logging.getLogger(__name__)

_STANDARD_CANDIDATES: tuple[str, ...] = (
    "/Applications/LibreOffice.app/Contents/MacOS/soffice",
    "/usr/bin/soffice",
    "/usr/bin/libreoffice",
    "/usr/local/bin/soffice",
    r"C:\Program Files\LibreOffice\program\soffice.exe",
    r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
)


def detect_libreoffice_binary(executable_path: str | None = None) -> Path | None:
    """Locate a runnable system LibreOffice binary if installed."""
    if executable_path:
        candidate = Path(executable_path).expanduser()
        if candidate.is_dir():
            for rel in ("program/soffice", "program/soffice.exe", "soffice", "soffice.exe"):
                nested = candidate / rel
                if nested.is_file() and os.access(nested, os.X_OK):
                    return nested.resolve()
        elif candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate.resolve()
        return None

    for name in ("soffice", "libreoffice"):
        found = shutil.which(name)
        if found:
            return Path(found).resolve()

    for raw in _STANDARD_CANDIDATES:
        candidate = Path(raw)
        if candidate.is_file() and (sys.platform == "win32" or os.access(candidate, os.X_OK)):
            return candidate.resolve()
    return None


class LocalLibreOfficeParser:
    """Office document parser backed by a user-installed local LibreOffice."""

    capabilities = ParserCapabilities(
        provider_id="local_libreoffice",
        extensions=(".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls"),
        supports_layout_pdf=True,
        supports_ocr=False,
        requires_network=False,
        display_name="本机 LibreOffice (高保真版式转换)",
        priority=50,
    )

    def __init__(
        self,
        *,
        config: ParserConfig | None = None,
        pdf_parser: BuiltinLightParser | None = None,
    ) -> None:
        self._config = config or ParserConfig(provider_id="local_libreoffice")
        self._pdf_parser = pdf_parser or BuiltinLightParser()

    def is_available(self, config: ParserConfig) -> tuple[bool, str | None]:
        if not config.enabled:
            return False, "provider disabled in configuration"
        binary = detect_libreoffice_binary(config.executable_path)
        if binary is None:
            return False, "未检测到本机 LibreOffice（soffice）可执行文件"
        return True, None

    def parse(self, source_path: Path, *, options: ParseOptions) -> ParsedDocument:
        path = Path(source_path)
        if not path.exists() or not path.is_file():
            raise FileNotFoundError(f"Source file not found: {path}")

        if not self._config.enabled:
            raise RuntimeError("local_libreoffice provider is disabled in configuration")
        binary = detect_libreoffice_binary(self._config.executable_path)
        if binary is None:
            raise RuntimeError("未检测到本机 LibreOffice（soffice）可执行文件")

        timeout = options.timeout_seconds or self._config.timeout_seconds
        try:
            with tempfile.TemporaryDirectory(prefix="ultrakb-lo-") as tmpdir:
                out_dir = Path(tmpdir)
                profile_dir = out_dir / "profile"
                cmd = [
                    str(binary),
                    "--headless",
                    "--nologo",
                    "--nodefault",
                    "--nofirststartwizard",
                    f"-env:UserInstallation={profile_dir.as_uri()}",
                    "--convert-to",
                    "pdf",
                    "--outdir",
                    str(out_dir),
                    str(path.resolve()),
                ]
                completed = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                    check=False,
                )
                if completed.returncode != 0:
                    stderr = (completed.stderr or completed.stdout or "").strip()[:200]
                    raise RuntimeError(
                        f"LibreOffice conversion failed (exit code {completed.returncode}): "
                        f"{stderr}"
                    )
                pdf_candidates = list(out_dir.glob("*.pdf"))
                if not pdf_candidates:
                    raise RuntimeError("LibreOffice 未生成 PDF 输出文件")
                pdf_doc = self._pdf_parser.parse(pdf_candidates[0], options=options)
                return replace(
                    pdf_doc,
                    provider_id=self.capabilities.provider_id,
                    metadata={
                        **dict(pdf_doc.metadata),
                        "libreoffice_binary": str(binary),
                        "source_extension": path.suffix.lower(),
                    },
                )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"LibreOffice 转换超时（>{timeout:.0f}s）") from exc
        except RuntimeError:
            raise
        except Exception as exc:
            logger.warning("LocalLibreOfficeParser failed on %s: %s", path.name, exc)
            raise RuntimeError(f"LocalLibreOfficeParser failed: {exc}") from exc


__all__ = ["LocalLibreOfficeParser", "detect_libreoffice_binary"]
