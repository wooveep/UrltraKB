"""Review PDF evidence and role settings before one explicit continuation request."""

from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
)

from ultrakb.application.recognition_actions import preview_recognition
from ultrakb.desktop.form_controls import FocusComboBox
from ultrakb.desktop.recognition_setup import RecognitionSetup
from ultrakb.runtime.requests import ContinueRecognition

ACTIONS = (
    ("补齐未识别范围", "continue_gaps"),
    ("切换当前识别路线补缺口", "switch_route"),
    ("明确重交状态未知的云任务", "resubmit_unknown"),
    ("从原件重新识别全部", "reprocess_all"),
    ("仅继续索引和编译", "downstream_only"),
    ("仅收集已知云任务资产", "collect_assets"),
    ("仅本地重解析保存的结果", "reparse_local"),
)


def _diagnostic_text(value):
    if value is None:
        return "尚无识别请求；接纳原件后可查看本地保存的诊断。"
    points = {
        "request_retained": "已保存识别请求",
        "dispatch_intent": "已保存派发意图，完成范围请看 attempt 状态",
        "verified_checkpoint": "已保存成功检查点，尚未冻结",
        "frozen": "已保存冻结结果",
        "target_bound": "目标已绑定",
    }
    lines = [
        f"识别请求：{value['request_id']}",
        f"操作：{value['operation_id']}",
        f"最后保存：{points.get(value['last_persisted_point'], value['last_persisted_point'])}",
        f"识别门槛：{value['gate'] or '尚未冻结'}",
        f"目标版本：{value['unit_revision_id'] or '尚未绑定'}",
        "识别放行与知识发布分别记录；知识发布请查看任务和发布回执。",
        "",
    ]
    for run in value["runs"]:
        lines.append(f"run：{run['run_id']} · execution：{run['execution_id']} · {run['state']}")
        for label, field in (("共同模型额度", "model_budget"), ("OCR 额度", "ocr_budget")):
            budget = run[field]
            if budget is None:
                lines.append(f"{label}：未记录")
                continue
            maximum = budget["max_calls"] if budget["max_calls"] is not None else "不设次数上限"
            lines.append(
                f"{label}：已用 {budget['used']} / {maximum} · {budget['model_budget_id']}"
            )
    lines.append("")
    for attempt in value["attempts"]:
        lines.append(
            f"物理页 {attempt['page']} · {attempt['backend']} · {attempt['state']}"
            f" · attempt：{attempt['attempt_id']} · run：{attempt['run_id']}"
        )
        if attempt["cloud_state"]:
            job = "已保存 job" if attempt["job_known"] else "未保存 job"
            lines.append(f"云任务最后持久状态：{attempt['cloud_state']} · {job}")
    counts = value["counts"]
    lines.append(
        f"显示最近记录：run {len(value['runs'])}/{counts['runs']}；"
        f"attempt {len(value['attempts'])}/{counts['attempts']}；检查点 {counts['checkpoints']}。"
    )
    labels = {action: label for label, action in ACTIONS}
    suggestions = "、".join(labels[action] for action in value["next_step"]["suggested_actions"])
    lines.extend(["", f"下一步：先刷新并核对继续预览，再明确选择：{suggestions}。"])
    return "\n".join(lines)


class RecognitionDialog(QDialog):
    def __init__(self, window, kb, source_id, *, scope=None):
        super().__init__(window)
        self.window, self.kb, self.source_id, self.scope = window, kb, source_id, scope
        self._preview, self._closed, self._busy = None, False, False
        self._preview_generation = 0
        self._settings_loaded = False
        self.setWindowTitle("PDF 识别与继续")
        self.resize(760, 660)
        layout = QVBoxLayout(self)
        self.status = QLabel(
            "预览和阅读只检查本地记录。确认继续会建立一个新用户轮次，保留历史结果。"
        )
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.action = FocusComboBox()
        for label, value in ACTIONS:
            self.action.addItem(label, value)
        self.action.currentIndexChanged.connect(self.reload)
        layout.addWidget(self.action)
        self.tabs = QTabWidget()
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.tabs.addTab(self.details, "固定范围与缺口")
        self.ocr = RecognitionSetup(window.io, "ocr", self)
        self.vision = RecognitionSetup(window.io, "vision", self)
        self.ocr.setEnabled(False)
        self.vision.setEnabled(False)
        self.tabs.addTab(self.ocr, "配置 OCR")
        self.tabs.addTab(self.vision, "配置图片理解")
        self.diagnostics = QPlainTextEdit()
        self.diagnostics.setObjectName("recognitionDiagnostics")
        self.diagnostics.setReadOnly(True)
        self.diagnostics.setPlainText("正在读取本地保存的诊断…")
        self.tabs.addTab(self.diagnostics, "诊断与恢复")
        layout.addWidget(self.tabs)
        actions = QHBoxLayout()
        self.save = QPushButton("保存此知识库的识别设置并预览")
        self.save.setEnabled(False)
        self.save.clicked.connect(self.save_settings)
        self.refresh = QPushButton("刷新预览")
        self.refresh.clicked.connect(self.reload)
        self.execute_button = QPushButton("确认继续")
        self.execute_button.setEnabled(False)
        self.execute_button.clicked.connect(self.execute)
        for button in (self.save, self.refresh, self.execute_button):
            actions.addWidget(button)
        layout.addLayout(actions)
        self.load_settings()
        self.reload()

    def load_settings(self):
        from ultrakb.application.settings import read_kb_config

        def loaded(value, error):
            if error or self._closed:
                if error and not self._closed:
                    self.status.setText("识别设置未读取，不能保存。请关闭窗口后重试。")
                return
            for panel, settings in ((self.ocr, value.ocr), (self.vision, value.vision)):
                panel.load_settings(settings)
                panel.setEnabled(True)
            self._settings_loaded = True
            self.save.setEnabled(True)

        self.window.io.submit(
            lambda: read_kb_config(self.kb), loaded, kb=self.kb, obsolete=lambda: self._closed
        )

    def reload(self):
        if self._closed:
            return
        self._preview_generation += 1
        generation = self._preview_generation
        self._preview = None
        self.execute_button.setEnabled(False)
        if self._busy:
            return
        self._busy = True
        action = self.action.currentData()

        def operation():
            preview = preview_recognition(self.kb, self.source_id, scope=self.scope, action=action)
            from ultrakb.application.recognition_diagnostics import recognition_diagnostics
            from ultrakb.application.recognition_reading import recognition_snapshot

            state = (
                recognition_snapshot(self.kb, preview.request_id, scope=self.scope)
                if preview.request_id
                else {}
            )
            diagnosis = (
                recognition_diagnostics(self.kb, preview.request_id, scope=self.scope)
                if preview.request_id
                else None
            )
            return preview, state, diagnosis

        def loaded(value, error):
            self._busy = False
            if self._closed:
                return
            if generation != self._preview_generation or action != self.action.currentData():
                self.reload()
                return
            if error:
                self.status.setText("记录繁忙或已变更，请刷新预览。")
                return
            self._preview, state, diagnosis = value
            frozen = state.get("frozen") or {}
            lines = [
                self.action.currentText(),
                "本次将保留原件和历史结果，使用新的有限额度。",
                f"物理页：{len(frozen.get('pages', [])) or '尚未完成清点'}",
                f"内容状态：{frozen.get('gate', '中断，已有成功检查点可读')}",
            ]
            for gap in frozen.get("gaps", []):
                lines.append(
                    f"第 {gap['page']} 页 · {gap['kind']} · {gap['status']}：{gap['reason']}"
                )
            for item in state.get("checkpoints", []):
                lines.append(f"第 {item['page']} 页已保存：{item['content']['text'][:200]}")
            self.details.setPlainText("\n\n".join(lines))
            self.diagnostics.setPlainText(_diagnostic_text(diagnosis))
            self.execute_button.setEnabled(True)

        self.window.io.submit(operation, loaded, kb=self.kb, obsolete=lambda: self._closed)

    def save_settings(self):
        from ultrakb.application.settings import apply_kb_config_patch
        from ultrakb.application.settings_data import KbConfigPatchRequest

        if not self._settings_loaded or self._closed:
            return
        try:
            ocr, ocr_key = self.ocr.draft()
            vision, vision_key = self.vision.draft()
            changes = {"kb": self.kb.name, "config": {"ocr": ocr, "vision": vision}}
            if ocr_key:
                changes["ocr_api_key"] = ocr_key
            if vision_key:
                changes["vision_api_key"] = vision_key
            request = KbConfigPatchRequest(**changes)
        except ValueError as error:
            self.status.setText(str(error))
            return

        def saved(_, error):
            self.status.setText(
                "设置未保存，请检查配置。" if error else "已保存，请核对新预览后继续。"
            )
            if not error:
                self.reload()

        self.window.io.submit(
            lambda: apply_kb_config_patch(self.kb, request),
            saved,
            kb=self.kb,
            exclusive=True,
            global_settings=True,
            obsolete=lambda: self._closed,
        )

    def execute(self):
        if self._preview is None or self._busy:
            return
        if self._preview.action != self.action.currentData():
            self.reload()
            return
        self.window.manager.submit(
            self.kb,
            [
                ContinueRecognition(
                    self._preview.model_dump_json(),
                    view_id=self.scope.view_id if self.scope else None,
                )
            ],
        )
        self._preview = None
        self.execute_button.setEnabled(False)
        self.status.setText("已提交，可在任务面板查看或停止；完成后刷新读取固定结果。")

    def done(self, result):
        self._closed = True
        super().done(result)
