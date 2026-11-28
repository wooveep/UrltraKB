# UltraKB 2.0.1

- 创作工坊支持将幻灯片导出为 `.pptx`。PPTX 采用统一版式，文字和表格可编辑。Deck 名称和导出文件名支持中文。
- Word 文档通过系统保存对话框导出当前预览版本的 `.docx`。
- Wiki 笔记按需渲染可见的公式、代码高亮和图表，减少切换阅读模式时的界面卡顿。
- 关闭桌面窗口后，应用在后台停止本地 Sidecar，窗口无需等待 Sidecar 启动或退出。

## 2.0 系列更新

- Tauri v2 桌面工作台提供知识库、任务、对话、Wiki 和设置界面，使用随包提供的本地 Python Sidecar。
- 导入默认使用宽松校验。可先发布摘要和通过校验的衍生页，再从任务诊断补跑选中的待补页。设置中可切换为严格校验。
- 内置轻量文档解析器，可按知识库配置本地 LibreOffice、本地 OCR 或远程 VLM OCR。宽松模式保存未识别的扫描件，后续可配置 OCR 补跑。全空白 PDF 会标明没有可用内容。
- 创作工坊新增 DOCX Studio，可用内置或上传的模板生成、预览和导出 Word 文档。幻灯片内置清爽商务、霓虹和编辑风格主题。
- 多个对话可并行运行。切换会话或工作区时，回答在后台生成，侧栏显示各会话的运行状态。
- 2.0 停止支持本地 Docling、Docling Serve 和 MinerU。旧配置选中这些解析器时，导入会自动使用内置轻量解析器。

## 升级与迁移

- 退出旧版应用并备份整个知识库。2.0 打开 SQLite v39–v41 知识库时会自动升级到 v42。需要回退时，使用升级前的备份。
- PySide6 桌面程序已退役。安装新版桌面包后，在工作台打开原知识库目录。独立 `ultrakb` CLI 与 `ultrakb-api` 继续可用。
- 旧 `.openkb` 库需要用 `ultrakb init` 创建新库并重新导入原始资料。请保留原库、原件和历史产物。

## 下载桌面版

| 平台 | 附件 | 安装方式 |
| --- | --- | --- |
| Debian 13 amd64 | `UltraKB-2.0.1-debian-amd64-desktop.deb` / `UltraKB-2.0.1-debian-amd64-desktop.AppImage` | 用 `apt` 安装 `.deb`，或授予 AppImage 执行权限后运行 |
| Debian 13 arm64 | `UltraKB-2.0.1-debian-arm64-desktop.deb` / `UltraKB-2.0.1-debian-arm64-desktop.AppImage` | 用 `apt` 安装 `.deb`，或授予 AppImage 执行权限后运行 |
| Windows x64 | `UltraKB-2.0.1-windows-x64-desktop-setup.exe` / `UltraKB-2.0.1-windows-x64-desktop.msi` / `UltraKB-2.0.1-windows-x64-desktop-portable.zip` | 运行安装包，或将便携包完整解压后运行 `Launch UltraKB.cmd`。缺少 WebView2 时，启动脚本会给出官方下载入口 |
| macOS arm64 | `UltraKB-2.0.1-macos-arm64-desktop.dmg` / `UltraKB-2.0.1-macos-arm64-desktop-app.zip` | 打开磁盘映像或解压，将 `UltraKB.app` 移到 Applications |

附件另含命令行和 Sidecar 包、对应的源码归档、构建收据与 `SHA256SUMS.txt`。

AppImage 使用系统的桌面库。若 Debian 13 最小化安装缺少 `libasound.so.2`，请安装 `libasound2t64`。

macOS 包使用 ad-hoc 签名，尚未经过 Apple 公证。先核对下载来源和 `SHA256SUMS.txt`。
首次打开后若 Gatekeeper 拦截，可在 **系统设置 → 隐私与安全性** 中为 UltraKB 选择
**仍要打开**。[Apple 首次打开说明](https://support.apple.com/zh-cn/102445)

桌面侧栏底部的 **关于 UltraKB · 源码与许可** 提供版本、源码提交、校验值和本机许可文件。
应用源码、依赖锁文件与构建脚本见本发行页各平台的 `-source.zip`。
