"""Read committed Word templates, with a compatibility path for older uploads."""

import json
from pathlib import Path
from typing import Any

from .artifacts import legacy_file, studio_artifacts
from .templates import BUILTIN_TEMPLATE_ID, _validate_slug, build_builtin_template_bytes

_PREFIX = "output/docx/templates/"


def template_paths(template_id: str) -> tuple[str, str]:
    directory = _PREFIX + _validate_slug(template_id, "模板 ID")
    return f"{directory}/template.docx", f"{directory}/meta.json"


def _builtin_metadata() -> dict[str, Any]:
    return {
        "id": BUILTIN_TEMPLATE_ID,
        "name": "内置标准报告模板",
        "filename": "builtin-report.docx",
        "builtin": True,
        "mode": "style_outline",
        "placeholders": [],
        "headings": ["一、背景与目标", "二、核心分析", "三、关键数据与对比", "四、结论与建议"],
        "table_count": 0,
        "created_at": None,
    }


def list_templates(kb_dir: Path) -> list[dict[str, Any]]:
    with studio_artifacts(kb_dir) as store:
        items: dict[str, dict] = {}
        epoch, after = store.epoch(), None
        while True:
            page = store.files(prefix=_PREFIX, epoch=epoch, after=after)
            for item in page.files:
                if item.path.endswith("/meta.json"):
                    meta = json.loads(store.read(item.path, revision_id=item.revision_id))
                    items[meta["id"]] = meta
            after = page.next_after
            if after is None:
                break
        for meta_file in (store.root / _PREFIX).glob("*/meta.json"):
            template_id = meta_file.parent.name
            if template_id in items:
                continue
            try:
                word, meta = template_paths(template_id)
                if not legacy_file(store.root, word).is_file():
                    continue
                data = json.loads(legacy_file(store.root, meta).read_bytes())
                if (
                    isinstance(data, dict)
                    and data.get("id") == template_id
                    and not store.tracks(meta)
                ):
                    items[template_id] = data
            except (OSError, ValueError):
                continue
        return [_builtin_metadata(), *(items[key] for key in sorted(items))]


def load_template_bytes(kb_dir: Path, template_id: str) -> tuple[bytes, dict[str, Any]]:
    if not template_id or template_id == BUILTIN_TEMPLATE_ID:
        return build_builtin_template_bytes(), _builtin_metadata()
    word, meta = template_paths(template_id)
    with studio_artifacts(kb_dir) as store:
        epoch = store.epoch()
        if not store.tracks(word, epoch=epoch):
            root = store.root
            try:
                raw = legacy_file(root, word).read_bytes()
                meta_file = legacy_file(root, meta)
                data = (
                    json.loads(meta_file.read_bytes())
                    if meta_file.is_file()
                    else {"id": template_id, "name": template_id}
                )
            except FileNotFoundError:
                if not store.tracks(word):
                    raise FileNotFoundError(f"未找到文档模板：{template_id}") from None
            else:
                if not store.tracks(word):
                    return raw, data
            # A concurrent first acceptance may have started projecting the legacy pair.
            epoch = store.epoch()
        try:
            return store.read(word, epoch=epoch), json.loads(store.read(meta, epoch=epoch))
        except FileNotFoundError as error:
            raise FileNotFoundError(f"未找到文档模板：{template_id}") from error
