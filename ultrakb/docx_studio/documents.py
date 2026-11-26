"""Read and publish Word documents and previews as main-store artifacts."""

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ultrakb.storage.artifact_store import ArtifactStore

from .artifacts import legacy_file, studio_artifacts
from .templates import _validate_slug

_DOCUMENTS_PREFIX = "output/docx/docs/"


def _paths(slug: str) -> tuple[str, str]:
    return f"{_DOCUMENTS_PREFIX}{slug}/{slug}.docx", f"{_DOCUMENTS_PREFIX}{slug}/meta.json"


class DocumentVersionChanged(ValueError):
    """The revision selected by the displayed preview is no longer available."""


def require_new_document(store: ArtifactStore, slug: str) -> None:
    for path in _paths(slug):
        try:
            store.entry(path)
        except FileNotFoundError:
            if not (store.root / path).exists():
                continue
        raise FileExistsError(f"同名文档「{slug}」已存在，请更换名称或勾选覆盖已有文档。")


def list_documents(kb_dir: Path) -> list[dict[str, Any]]:
    with studio_artifacts(kb_dir) as store:
        docs: dict[str, dict] = {}
        epoch, after = store.epoch(), None
        while True:
            page = store.files(prefix=_DOCUMENTS_PREFIX, epoch=epoch, after=after)
            for item in page.files:
                if item.path.endswith("/meta.json"):
                    meta = json.loads(store.read(item.path, revision_id=item.revision_id))
                    docs[meta["name"]] = meta
            after = page.next_after
            if after is None:
                break
        # Older Studio documents predate artifact acceptance and live on disk.
        for meta_file in (store.root / _DOCUMENTS_PREFIX).glob("*/meta.json"):
            if meta_file.parent.name in docs:
                continue
            try:
                _, path = _paths(_validate_slug(meta_file.parent.name, "文档名称"))
                if store.tracks(path):
                    continue
                meta = json.loads(legacy_file(store.root, path).read_bytes())
            except (OSError, ValueError):
                continue
            if isinstance(meta, dict) and meta.get("name"):
                docs.setdefault(meta["name"], meta)
        return [
            {key: value for key, value in item.items() if key != "preview_html"}
            for item in sorted(
                docs.values(), key=lambda item: item.get("created_at") or "", reverse=True
            )
        ]


def _legacy_version(raw: bytes) -> str:
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def read_document_meta(kb_dir: Path, name: str) -> dict[str, Any]:
    word, meta_path = _paths(_validate_slug(name, "文档名称"))
    try:
        with studio_artifacts(kb_dir) as store:
            epoch = store.epoch()
            if not store.tracks(word, epoch=epoch) and not store.tracks(meta_path, epoch=epoch):
                try:
                    meta = json.loads(legacy_file(store.root, meta_path).read_bytes())
                    raw = legacy_file(store.root, word).read_bytes()
                except FileNotFoundError:
                    if not store.tracks(word):
                        raise
                else:
                    if not store.tracks(word):
                        return {**meta, "content_version": _legacy_version(raw)}
                # First acceptance precedes any changes to either projected copy.
                epoch = store.epoch()
            content = store.entry(word, epoch=epoch)
            meta = json.loads(store.read(meta_path, epoch=epoch))
            return {**meta, "content_version": content.revision_id}
    except FileNotFoundError as error:
        raise FileNotFoundError(f"未找到已生成的文档：{name}") from error


def read_document_bytes(kb_dir: Path, name: str, content_version: str | None = None) -> bytes:
    path, _ = _paths(_validate_slug(name, "文档名称"))
    try:
        with studio_artifacts(kb_dir) as store:
            if content_version and not content_version.startswith("sha256:"):
                return store.read(path, revision_id=content_version, accepted_only=True)
            epoch = store.epoch()
            if store.tracks(path, epoch=epoch):
                raw = store.read(path, epoch=epoch)
            else:
                raw = legacy_file(store.root, path).read_bytes()
            if content_version is not None and _legacy_version(raw) != content_version:
                raise DocumentVersionChanged("文档已更新，请重新打开预览后导出。")
            return raw
    except FileNotFoundError as error:
        if content_version is not None:
            raise DocumentVersionChanged("预览对应的文档版本已不可用，请重新打开预览。") from error
        raise FileNotFoundError(f"未找到文档文件：{name}.docx") from error


def publish_document(
    store: ArtifactStore,
    *,
    slug: str,
    title: str,
    template_id: str,
    template_name: str,
    intent: str,
    docx_bytes: bytes,
    preview_html: str,
    replace: bool,
    execution_id: str,
    publication_id: str,
    check_cancelled,
) -> dict[str, Any]:
    path, meta_path = _paths(slug)
    meta = {
        "name": slug,
        "title": title or slug,
        "template_id": template_id,
        "template_name": template_name,
        "intent": intent,
        "path": path,
        "size_bytes": len(docx_bytes),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "preview_html": preview_html,
    }
    try:
        revisions = store.save_group(
            {path: docx_bytes, meta_path: json.dumps(meta, ensure_ascii=False).encode("utf-8")},
            replace=replace,
            execution_id=execution_id,
            evidence_publication_id=publication_id,
            check_cancelled=check_cancelled,
        )
    except FileExistsError as error:
        raise FileExistsError(f"无法写入同名文档「{slug}」，请检查覆盖选项或更换名称。") from error
    for revision in revisions:
        store.sync(revision.path, revision_id=revision.revision_id, check_cancelled=check_cancelled)
    return {**meta, "content_version": revisions[0].revision_id}
