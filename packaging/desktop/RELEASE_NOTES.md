# UltraKB 2.0.0

- Tauri v2 桌面工作台提供知识库、任务、对话、Wiki 和设置界面，使用随包提供的本地 Python Sidecar。
- 导入默认使用宽松校验。可先发布摘要和通过校验的衍生页，再从任务诊断补跑选中的待补页。设置中可切换为严格校验。
- 内置轻量文档解析器，支持配置其他解析服务。Office 文件可通过本机 LibreOffice 或支持对应格式的解析服务转换。

## 下载桌面版

| 平台 | 附件 | 安装方式 |
| --- | --- | --- |
| Debian 13 amd64 | `UltraKB-2.0.0-debian-amd64-desktop.deb` / `UltraKB-2.0.0-debian-amd64-desktop.AppImage` | 用 `apt` 安装 `.deb`，或授予 AppImage 执行权限后运行 |
| Debian 13 arm64 | `UltraKB-2.0.0-debian-arm64-desktop.deb` / `UltraKB-2.0.0-debian-arm64-desktop.AppImage` | 用 `apt` 安装 `.deb`，或授予 AppImage 执行权限后运行 |
| Windows x64 | `UltraKB-2.0.0-windows-x64-desktop-setup.exe` / `UltraKB-2.0.0-windows-x64-desktop.msi` / `UltraKB-2.0.0-windows-x64-desktop-portable.zip` | 运行安装包，或将便携包完整解压后运行 `Launch UltraKB.cmd`。缺少 WebView2 时，启动脚本会给出官方下载入口 |
| macOS arm64 | `UltraKB-2.0.0-macos-arm64-desktop.dmg` / `UltraKB-2.0.0-macos-arm64-desktop-app.zip` | 打开磁盘映像或解压，将 `UltraKB.app` 移到 Applications |

附件另含命令行和 Sidecar 包、对应的源码归档、构建收据与 `SHA256SUMS.txt`。
