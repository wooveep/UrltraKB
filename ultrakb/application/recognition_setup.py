"""Application use cases for local CPU OCR packaging, Baidu PaddleOCR, and Vision setup."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from ultrakb.config import DEFAULT_CONFIG, load_global_config, resolve_effective_config
from ultrakb.recognition.cpu_profile import ENGINE_VERSION, PROFILE_ID, RUNTIME_VERSION
from ultrakb.recognition.local import LocalOcrUnavailable, installed_profile, profile_root
from ultrakb.recognition.rapidocr_bridge import is_rapidocr_installed
from ultrakb.recognition_config import (
    OcrConfig,
    VisionConfig,
    endpoint_identity,
    paired_credential,
)

PADDLE_OCR_DEFAULT_ENDPOINT = "https://paddleocr.aistudio-app.com/api/v2/ocr/jobs"
PADDLE_OCR_MODELS: tuple[str, ...] = ("PaddleOCR-VL-1.6", "PP-StructureV3")


def _effective_values(kb_dir: Path | None) -> dict[str, Any]:
    if kb_dir is None:
        return {**DEFAULT_CONFIG, **load_global_config()}
    return resolve_effective_config(kb_dir)[0]


def _check_online_install_readiness() -> tuple[bool, str | None]:
    """Check whether one-click online installation of the locked CPU profile can run here."""
    if getattr(sys, "frozen", False):
        return False, "当前为独立打包客户端，请直接导入离线包 (.zip) 完成本地 OCR 安装。"
    if shutil.which("uv") is None:
        return (
            False,
            "本机未检测到 uv，请直接导入预构建离线包 (.zip)，或在环境中安装 rapidocr-onnxruntime。",
        )
    try:
        info = subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                "import sys,json; print(json.dumps([sys.base_prefix, list(sys.version_info[:3])]))",
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        base, version = json.loads(info.stdout)
        if version != [3, 12, 13] or not (Path(base) / "BUILD").is_file():
            return (
                False,
                "在线构建离线包需要独立版 CPython 3.12.13；建议直接导入预构建离线包 (.zip)，"
                "或执行 pip install rapidocr-onnxruntime。",
            )
    except Exception:
        return (
            False,
            "无法检测本机 Python 构建环境，建议直接导入预构建离线包 (.zip)。",
        )
    return True, None


def get_local_ocr_status() -> dict[str, Any]:
    """Inspect local RapidOCR readiness without importing heavy engines or touching network."""
    locked_installed = False
    locked_path = str(profile_root())
    locked_reason: str | None = None
    engine_version = ENGINE_VERSION
    runtime_version = RUNTIME_VERSION

    try:
        root, manifest = installed_profile()
        locked_installed = True
        locked_path = str(root)
        engine_version = str(manifest.get("engine_version") or ENGINE_VERSION)
        runtime_version = str(manifest.get("runtime_version") or RUNTIME_VERSION)
    except LocalOcrUnavailable as exc:
        locked_reason = str(exc)

    py_installed = is_rapidocr_installed()
    can_online, online_reason = _check_online_install_readiness()

    if locked_installed:
        active_source = "offline_package"
        install_hint = "已安装锁定版离线 CPU OCR 包（PP-OCRv4 ONNX），可完全离线运行。"
    elif py_installed:
        active_source = "python_env"
        install_hint = "当前 Python 环境已安装 rapidocr-onnxruntime，可直接离线运行 CPU OCR。"
    else:
        active_source = "none"
        install_hint = (
            "未安装本地离线 OCR。推荐导入已校验的 RapidOCR 离线包 (.zip)，"
            "或点击在线安装（也可在当前环境执行 pip install rapidocr-onnxruntime）。"
        )

    return {
        "available": locked_installed or py_installed,
        "active_source": active_source,
        "locked_profile": {
            "installed": locked_installed,
            "profile_id": PROFILE_ID,
            "path": locked_path,
            "engine_version": engine_version,
            "runtime_version": runtime_version,
            "reason": locked_reason,
        },
        "python_package": {
            "installed": py_installed,
            "module": "rapidocr_onnxruntime" if py_installed else None,
        },
        "can_install_online": can_online,
        "online_install_reason": online_reason,
        "install_hint": install_hint,
    }


def _make_stop_checker(cancelled: Callable[[], bool]) -> Callable[[], None]:
    def _check_stop() -> None:
        if cancelled():
            raise RuntimeError("操作已取消")

    return _check_stop


def install_local_ocr_package(
    *,
    wheelhouse: str | None = None,
    cancelled: Callable[[], bool] = lambda: False,
) -> dict[str, Any]:
    """Explicitly install the locked CPU RapidOCR offline distribution."""
    from ultrakb.recognition.cpu_install import install_local_cpu

    wheelhouse_path: Path | None = None
    if wheelhouse is not None and wheelhouse.strip():
        candidate = Path(wheelhouse.strip()).expanduser()
        if not candidate.is_dir():
            raise ValueError(f"指定的离线 wheelhouse 目录不存在：{candidate}")
        wheelhouse_path = candidate

    install_local_cpu(
        wheelhouse=wheelhouse_path,
        check_stop=_make_stop_checker(cancelled),
    )
    return get_local_ocr_status()


def import_local_ocr_package(
    package_path: str,
    *,
    cancelled: Callable[[], bool] = lambda: False,
) -> dict[str, Any]:
    """Validate hashes, run self-check, and atomically import a local CPU OCR .zip package."""
    from ultrakb.recognition.cpu_package import import_cpu_package

    cleaned = package_path.strip()
    if not cleaned:
        raise ValueError("请选择本地 RapidOCR 离线包 (.zip) 文件")
    candidate = Path(cleaned).expanduser()
    if not candidate.is_file():
        raise ValueError(f"离线包文件不存在：{candidate}")
    if candidate.suffix.lower() != ".zip":
        raise ValueError("离线包必须是 .zip 格式的 UltraKB RapidOCR 发行包")

    import_cpu_package(candidate, check_stop=_make_stop_checker(cancelled))
    return get_local_ocr_status()


def export_local_ocr_package(
    destination_path: str,
    *,
    cancelled: Callable[[], bool] = lambda: False,
) -> dict[str, Any]:
    """Export the installed locked CPU OCR distribution to a verified .zip archive."""
    from ultrakb.recognition.cpu_package import export_cpu_package

    cleaned = destination_path.strip()
    if not cleaned:
        raise ValueError("请指定离线包导出路径 (.zip)")
    target = Path(cleaned).expanduser()
    if target.suffix.lower() != ".zip":
        target = target.with_suffix(".zip")
    if not target.parent.exists():
        raise ValueError(f"导出目录不存在：{target.parent}")
    if target.exists():
        raise ValueError(f"目标文件已存在，请更换文件名：{target}")

    return export_cpu_package(target, check_stop=_make_stop_checker(cancelled))


def test_paddle_ocr_connection(
    *,
    kb_dir: Path | None = None,
    endpoint: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
    timeout: float = 15.0,
) -> dict[str, Any]:
    """Probe Baidu PaddleOCR endpoint reachability and token authentication without billing."""
    effective = _effective_values(kb_dir)
    configured = OcrConfig.model_validate(effective.get("ocr") or {})
    target_endpoint = (endpoint or "").strip() or configured.endpoint or PADDLE_OCR_DEFAULT_ENDPOINT
    target_model = (model or "").strip() or configured.model or PADDLE_OCR_MODELS[0]
    endpoint_identity(target_endpoint)

    token = (api_key or "").strip() or paired_credential(kb_dir, "ocr", target_endpoint).key
    if not token:
        raise ValueError("请先填写百度飞桨 OCR API Token（或先保存已配对的密钥）")

    probe_url = target_endpoint.rstrip("/") + "/probe-connection-check"
    started = time.perf_counter()
    try:
        with httpx.Client(follow_redirects=False, trust_env=False, timeout=timeout) as client:
            response = client.get(
                probe_url,
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            )
    except httpx.TimeoutException:
        latency_ms = round((time.perf_counter() - started) * 1000.0, 1)
        return {
            "ok": False,
            "endpoint": target_endpoint,
            "model": target_model,
            "status_code": None,
            "latency_ms": latency_ms,
            "message": "连接百度飞桨 OCR 接口超时，请检查网络或代理设置",
        }
    except httpx.RequestError as exc:
        latency_ms = round((time.perf_counter() - started) * 1000.0, 1)
        return {
            "ok": False,
            "endpoint": target_endpoint,
            "model": target_model,
            "status_code": None,
            "latency_ms": latency_ms,
            "message": f"无法连接飞桨 OCR 接口：{type(exc).__name__}",
        }

    latency_ms = round((time.perf_counter() - started) * 1000.0, 1)
    code = response.status_code
    if code in {401, 403}:
        return {
            "ok": False,
            "endpoint": target_endpoint,
            "model": target_model,
            "status_code": code,
            "latency_ms": latency_ms,
            "message": f"百度飞桨 API Token 无效或无权限（HTTP {code}）",
        }
    if code in {200, 400, 404, 405, 422}:
        return {
            "ok": True,
            "endpoint": target_endpoint,
            "model": target_model,
            "status_code": code,
            "latency_ms": latency_ms,
            "message": f"已连通百度飞桨 OCR 接口且鉴权通过（{target_model}，{latency_ms} ms）",
        }
    return {
        "ok": False,
        "endpoint": target_endpoint,
        "model": target_model,
        "status_code": code,
        "latency_ms": latency_ms,
        "message": f"飞桨 OCR 接口返回异常状态（HTTP {code}）",
    }


def test_and_verify_vision_connection(
    *,
    kb_dir: Path | None = None,
    source: str = "reuse_main",
    model: str | None = None,
    endpoint: str | None = None,
    api_key: str | None = None,
    cancelled: Callable[[], bool] = lambda: False,
) -> dict[str, Any]:
    """Run the synthetic red/blue image verification against the selected vision model."""
    from ultrakb.application.recognition_connections import verify_vision_connection

    if source not in {"reuse_main", "dedicated"}:
        raise ValueError("Unsupported vision source; expected 'reuse_main' or 'dedicated'")

    effective = _effective_values(kb_dir)
    configured = VisionConfig.model_validate(effective.get("vision") or {})
    reuse_main = source == "reuse_main"

    if reuse_main:
        target_model = str(effective["model"])
        target_endpoint: str | None = None
        target_key: str | None = None
    else:
        target_model = (model or "").strip() or configured.model
        target_endpoint = (endpoint or "").strip() or configured.endpoint
        if not target_endpoint:
            raise ValueError("专用视觉模型需要填写完整的 HTTPS 接口地址")
        endpoint_identity(target_endpoint)
        target_key = (api_key or "").strip() or paired_credential(
            kb_dir, "vision", target_endpoint
        ).key
        if not target_key:
            raise ValueError("专用视觉模型需要填写 API 密钥（或先保存已配对的密钥）")

    try:
        digest = verify_vision_connection(
            target_model,
            target_endpoint,
            target_key,
            reuse_main=reuse_main,
            root=kb_dir,
            cancelled=cancelled,
        )
    except Exception as exc:
        return {
            "verified": False,
            "verified_connection": None,
            "source": source,
            "model": target_model,
            "message": f"视觉能力实测未通过：{exc}",
        }

    return {
        "verified": True,
        "verified_connection": digest,
        "source": source,
        "model": target_model,
        "message": f"红蓝测试图识别通过（{target_model}），视觉理解能力已验证",
    }


__all__ = [
    "PADDLE_OCR_DEFAULT_ENDPOINT",
    "PADDLE_OCR_MODELS",
    "export_local_ocr_package",
    "get_local_ocr_status",
    "import_local_ocr_package",
    "install_local_ocr_package",
    "test_and_verify_vision_connection",
    "test_paddle_ocr_connection",
]
