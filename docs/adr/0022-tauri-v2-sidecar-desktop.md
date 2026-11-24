---
status: accepted
---

# 桌面端采用 Tauri v2 + 本地 Python Sidecar 架构

UltraKB Release 2.0.0 将桌面端从 PySide6 + Qt Widgets 重构为位于独立目录 `desktop-tauri/` 的 **Tauri v2（Rust 壳）+ React 19 + TypeScript + Vite + Tailwind + Radix/shadcn** 应用，并通过本地 Python Sidecar Daemon 复用现有共享业务层与多进程任务隔离能力。CLI（`ultrakb`）与独立 REST API（`ultrakb-api`）继续保留。

此决定取代 [ADR-0001](0001-native-desktop-with-cli-and-rest.md) 中“不采用内嵌网页界面、以 PySide6 实现桌面端”的约束，取代 [ADR-0002](0002-shared-use-cases-and-isolated-desktop-tasks.md) 中“桌面不启动本地 HTTP 服务”的约束，并取代 [ADR-0003](0003-browser-free-content-rendering.md) 中“全面禁止浏览器渲染链路、采用 Node MathJax 与 Merman 静态渲染”的约束；[ADR-0002](0002-shared-use-cases-and-isolated-desktop-tasks.md) 确立的三入口共享 `ultrakb/application/` 用例、单库写入串行化、凭证隔离与 `spawn` 子进程隔离原则继续保留。

## 通信与安全边界

- **本地 Sidecar 生命周期**：Rust 壳管理单实例（`tauri-plugin-single-instance`）与系统托盘，拉起仅监听 `127.0.0.1:0` 的 `ultrakb-daemon --port 0 --parent-pid <pid>`，经临时握手文件交换端口与进程元数据并探活 `/api/v1/health`。Windows 绑定 Job Object（`KILL_ON_JOB_CLOSE`），Linux/macOS 通过 `parent-pid` 看护防止孤儿进程；退出前调用优雅关机接口回收全部子进程。
- **零泄露鉴权与资产代理**：每次启动由 Rust 生成 256-bit 随机 `ULTRAKB_API_TOKEN` 经环境变量/标准输入注入 Sidecar；图片、PDF 单页快照、图谱与 Deck 二进制资源经由 Rust 自定义协议 `ultrakb-asset://` 反向代理并自动附加 Bearer Token，杜绝通过 URL query 泄露令牌。
- **统一事件与持久化对账**：Sidecar 暴露统一 SSE 端点 `GET /api/v1/runtime/events`，遵循 `ultrakb.runtime.event.v1` 契约并携带单调 `seq` 支持 `Last-Event-ID` 续传；任务终态与诊断记录始终以 SQLite 与持久化收据对账为准，消除内存队列丢事件隐患。

## 取舍与平台防线

- 渲染栈回归 WebView 原生 `markdown-it` + `KaTeX` + `Mermaid.js` + `Shiki`，接受引入系统 WebView 的平台差异成本，以消除静态渲染链与 PySide6 维护开销，并将安装包体积缩减 250MB 以上。
- **四平台防线（Windows x64 / macOS arm64 / Linux Debian amd64 & arm64）**：Windows 便携包内置 Evergreen WebView2 前置检测与离线引导；Linux 打包声明 `libwebkit2gtk-4.1` / `libgtk-3` / `libayatana-appindicator3` 并预置 `WEBKIT_DISABLE_DMABUF_RENDERER=1` GPU 降级兜底；300–500 页大 PDF 严禁整本交由 WebView 渲染，沿用后端按页按需输出与前端虚拟滚动。
- **退役闸门**：旧 `ultrakb/desktop/`、`ultrakb/rendering/` 及 `PySide6-Essentials` / `shiboken6` 依赖在四平台全量验收通过后的 2.0.0 GA 正式移除。

完整架构与契约见 [Release 2.0.0 Tauri 桌面端重构方案](../release2.0.0/02-tauri-desktop-refactor.md)。
