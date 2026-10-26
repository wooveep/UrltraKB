"""Optional role drafts. Rendering and skipping never install or contact a service."""

from PySide6.QtWidgets import (
    QFileDialog,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ultrakb.desktop.form_controls import FocusComboBox
from ultrakb.recognition_config import OcrConfig, VisionConfig


class RecognitionSetup(QWidget):
    def __init__(self, io, role, parent=None):
        super().__init__(parent)
        self.io, self.role, self.busy = io, role, False
        self.verified = None
        self.setObjectName(role + "Setup")
        layout = QVBoxLayout(self)
        explanation = QLabel(
            "OCR 将扫描正文转为文字。可跳过，稍后从原件补识别；本地环境只在点击安装后下载。"
            if role == "ocr"
            else "图片理解仅描述原图，可独立配置或跳过；启用前请验证图文能力。"
        )
        explanation.setWordWrap(True)
        layout.addWidget(explanation)
        form = QFormLayout()
        self.choice = FocusComboBox()
        for label, value in (
            (
                ("跳过，保持关闭", "off"),
                ("本地 CPU", "local_light"),
                ("在线 Paddle jobs", "cloud_full"),
            )
            if role == "ocr"
            else (
                ("跳过，保持关闭", "off"),
                ("独立图片模型", "dedicated"),
                ("显式复用主模型连接", "reuse_main"),
            )
        ):
            self.choice.addItem(label, value)
        form.addRow("使用方式", self.choice)
        self.endpoint = QLineEdit(OcrConfig().endpoint if role == "ocr" else "")
        self.endpoint.setAccessibleName(role + " endpoint")
        self.model = QLineEdit(OcrConfig().model if role == "ocr" else VisionConfig().model)
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setAccessibleName(role + " API Key")
        form.addRow("端点", self.endpoint)
        form.addRow("模型", self.model)
        form.addRow("独立 API Key", self.key)
        layout.addLayout(form)
        self.install = QPushButton(
            "安装本地 CPU 环境" if role == "ocr" else "验证图片能力（发送合成图片）"
        )
        self.install.clicked.connect(self.perform)
        layout.addWidget(self.install)
        if role == "ocr":
            self.import_button = QPushButton("导入已准备的离线 CPU 包…")
            self.import_button.clicked.connect(self.import_package)
            layout.addWidget(self.import_button)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        layout.addStretch()
        for control in (self.choice, self.endpoint, self.model, self.key):
            (
                control.currentIndexChanged if control is self.choice else control.textChanged
            ).connect(self.changed)
        self.changed()

    def changed(self):
        self.verified = None
        selected = self.choice.currentData()
        connection = selected in {"cloud_full", "dedicated"}
        for field in (self.endpoint, self.model, self.key):
            field.setEnabled(connection and not self.busy)
        self.install.setEnabled(
            not self.busy and selected in {"local_light", "dedicated", "reuse_main"}
        )

    def load_settings(self, settings):
        selected = (
            settings.backend
            if self.role == "ocr" and settings.mode == "auto"
            else settings.source
            if self.role == "vision" and settings.enabled
            else "off"
        )
        self.choice.setCurrentIndex(self.choice.findData(selected))
        self.model.setText(settings.model)
        self.endpoint.setText(settings.endpoint or "")
        if self.role == "vision":
            self.verified = settings.verified_connection

    def draft(self):
        selected = self.choice.currentData()
        if self.role == "ocr":
            value = OcrConfig(
                mode="off" if selected == "off" else "auto",
                backend=selected if selected != "off" else "local_light",
                endpoint=self.endpoint.text().strip(),
                model=self.model.text().strip(),
            )
        else:
            if selected != "off" and self.verified is None:
                raise ValueError("请先验证图片能力，或选择跳过。")
            value = VisionConfig(
                enabled=selected != "off",
                source=selected if selected != "off" else "dedicated",
                endpoint=self.endpoint.text().strip() or None,
                model=self.model.text().strip(),
                verified_connection=self.verified,
            )
        # The settings API merges these visible fields with the latest saved
        # admission policy; a stale dialog must not replace hidden limits.
        return value.model_dump(mode="json", exclude_unset=True), (
            (self.key.text().strip() or None) if selected in {"cloud_full", "dedicated"} else None
        )

    def perform(self):
        selected = self.choice.currentData()
        if self.busy or selected == "off":
            return
        import sys

        python = None
        if self.role == "ocr" and getattr(sys, "frozen", False):
            python, _ = QFileDialog.getOpenFileName(self, "选择独立 CPython 3.12.13 解释器")
            if not python:
                return
        self.busy = True
        self.install.setEnabled(False)
        self.status.setText("正在安装…" if self.role == "ocr" else "正在验证合成图片…")
        endpoint, model, key = (
            self.endpoint.text().strip(),
            self.model.text().strip(),
            self.key.text().strip(),
        )

        def operation():
            if self.role == "ocr":
                from ultrakb.recognition.cpu_install import install_local_cpu

                return install_local_cpu(python=python)[1]["profile_id"]
            from ultrakb.application.recognition_connections import verify_vision_connection

            return verify_vision_connection(
                model, endpoint or None, key or None, reuse_main=selected == "reuse_main"
            )

        def finished(result, error):
            self.busy = False
            if not error and self.role == "vision":
                self.verified = result
            self.status.setText(
                "已安装，可离线使用。"
                if not error and self.role == "ocr"
                else "图片能力验证通过。"
                if not error
                else "未完成，请检查配置或跳过；原选择已保留。"
            )
            self.install.setEnabled(True)

        self.io.submit(operation, finished, global_settings=True)

    def import_package(self):
        if self.busy:
            return
        package, _ = QFileDialog.getOpenFileName(
            self, "导入相同平台的 CPU 包", "", "CPU 包 (*.zip)"
        )
        if not package:
            return
        self.busy = True
        self.install.setEnabled(False)
        self.status.setText("正在校验离线包…")

        def operation():
            from ultrakb.recognition.cpu_package import import_cpu_package

            return import_cpu_package(package)

        def finished(_, error):
            self.busy = False
            self.install.setEnabled(True)
            self.status.setText(
                "离线包已安装并通过自检。"
                if not error
                else "导入或自检未完成，请检查包与平台是否匹配。"
            )

        self.io.submit(operation, finished, global_settings=True)
