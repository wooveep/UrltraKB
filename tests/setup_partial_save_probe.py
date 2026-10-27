"""Drive real Qt creation with an optional one-shot libc filesystem failure."""

import json
import os
import sys
import time
from pathlib import Path


def main():
    root = Path(sys.argv[1]).resolve()
    failed = sys.argv[2] == "1"
    root.mkdir(parents=True, exist_ok=False)
    for key in list(os.environ):
        if (
            key.startswith(("LLM_", "OPENAI_", "ANTHROPIC_"))
            or key
            in {
                "ULTRAKB_DIR",
                "ULTRAKB_KB_ROOT",
            }
            or any(word in key.upper() for word in ("API_KEY", "API_TOKEN", "ACCESS_TOKEN"))
        ):
            os.environ.pop(key)
    os.environ.update(
        ULTRAKB_CONFIG_DIR=str(root / "settings"),
        XDG_CONFIG_HOME=str(root / "qt-settings"),
        PYTHON_DOTENV_DISABLED="1",
        LITELLM_LOCAL_MODEL_COST_MAP="true",
    )
    from PySide6.QtWidgets import QLabel, QMessageBox, QStatusBar

    from ultrakb.application.settings import read_settings_view
    from ultrakb.desktop.setup_wizard import SetupWizard
    from ultrakb.desktop.verification import create_application
    from ultrakb.desktop.window import Workbench

    app = create_application(settings_dir=root / "qt-settings")
    app.setQuitOnLastWindowClosed(False)
    window = Workbench(history_dir=root / "tasks", first_use=True)
    window.resize(1366, 768)
    window.show()
    kb = root / "libraries/PartialSaveKB"

    def wait(condition, seconds=30):
        deadline = time.monotonic() + seconds
        while not condition():
            app.processEvents()
            time.sleep(0.01)
            assert time.monotonic() < deadline, window.statusBar().currentMessage()
        app.processEvents()

    try:
        wait(lambda: any(w.isVisible() for w in window.findChildren(SetupWizard)))
        wizard = next(w for w in window.findChildren(SetupWizard) if w.isVisible())
        wait(lambda: wizard.connection.view is not None)
        wizard.skip.click()
        wizard.ocr_setup.choice.setCurrentIndex(wizard.ocr_setup.choice.findData("local_light"))
        wizard.primary.click()
        wizard.skip.click()
        wizard.name.setText(kb.name)
        wizard.directory.setText(str(kb.parent))
        wizard.primary.click()
        assert not kb.exists()
        wizard.primary.click()
        wait(lambda: window.kb == kb and not window.io._callbacks)
        settings = read_settings_view(kb)
        assert settings.values.ocr.mode == ("off" if failed else "auto")
        assert not settings.values.vision.enabled
        assert not settings.values.has_api_key
        assert not window.manager.tasks()
        assert "rapidocr" not in sys.modules and "onnxruntime" not in sys.modules
        assert not (root / "settings/recognition").exists()
        visible = [w.text() for w in app.allWidgets() if isinstance(w, QLabel) and w.isVisible()]
        visible += [w.currentMessage() for w in app.allWidgets() if isinstance(w, QStatusBar)]
        partial = any("识别设置未保存" in value for value in visible)
        report = {
            "created_kbs": len(list(kb.parent.iterdir())),
            "recognition_work_started": False,
            "partial_save_visible": partial,
            "visible_text": visible,
            "settings": settings.model_dump(mode="json"),
        }
        if failed:
            events = [
                json.loads(line)
                for line in (root / "replace-events.jsonl").read_text().splitlines()
            ]
            assert [event["injected_errno"] for event in events] == [5, 0]
            assert all(event["pid"] == os.getpid() for event in events)
            report["filesystem_events"] = events
        assert window.grab().save(str(root / "created.png"))
        for index, notice in enumerate(
            w for w in window.findChildren(QMessageBox) if w.isVisible()
        ):
            assert notice.grab().save(str(root / f"notice-{index}.png"))
        (root / "observation.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        )
        assert partial is failed, (
            "A retained KB must visibly report optional settings that were not saved"
        )
    finally:
        for notice in window.findChildren(QMessageBox):
            if notice.isVisible():
                notice.accept()
        window.request_quit()
        wait(window.shutdown_complete, 20)
    (root / "result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
