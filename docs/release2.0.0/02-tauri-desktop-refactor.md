# 02. Tauri v2 页面重构与后端 Sidecar 服务化方案

> 对应总方案：[README.md](./README.md) · 配套核心层改造：[01-core-ingest-resilience.md](./01-core-ingest-resilience.md)  
> 涵盖已定稿决策：**D1（双线并行 + Stage 0 契约冻结）**、**D5（React 19 + TS + Tailwind + Radix）**、**D6（四平台全覆盖 + GA 退役 PySide6）**

---

## 1. 现有展示层与交互耦合审计

当前仓库实际具备三入口（`pyproject.toml:73-76`）：`ultrakb`（CLI）、`ultrakb-api`（25 个 `api*.py` 模块，4,292 行）、`ultrakb-desktop`（PySide6，98 个文件 / 17,516 行）。解耦重点如下：

1. **桌面独占能力补齐到 Sidecar API**：
   - `ultrakb/runtime/tasks.py`（`TaskManager`）仅在 `desktop/window.py` 进程内调用，需通过统一路由暴露任务提交、停止、单文档与单页级重试、历史清理与实时事件流；
   - `POST /api/v1/add` 仅支持 HTTP 上传拷贝，需新增**本地绝对路径/目录递归/批量 URL 零拷贝直导**路由；
   - 补齐模型连通测试、解析器 Provider 探活、损坏 KB 诊断修复（含缺失 `-wal/-shm` 恢复）、批量移除预览、原文引用核对（`answer_citations.py`）路由。
2. **下沉误放在 `desktop/` 的非 Qt 核心逻辑**：
   - `desktop/chat_outbox.py`、`desktop/task_status.py` 与去 Qt 化的 `pending_dispatcher` 迁入 `ultrakb/runtime/`；
   - 消除 `150ms`/`1000ms` `QTimer` 轮询，统一收敛 `watch_service.py` 与 `runtime/watch.py` 到 `NativeWatchRegistry`。
3. **拆分临近 800 行硬红线的文件（`tests/test_file_size.py`）**：
   - `ultrakb/api.py`（790 行）→ `api_{chat,ingest,watch}_router.py`；
   - `ultrakb/runtime/tasks.py`（795 行）→ `runtime/{event_bus,scheduler}.py`；
   - `ultrakb/config.py`（786 行）→ `config_registry.py`。
4. **清理 CLI 遗留副作用**：常驻 Sidecar 严禁调用改写全局 `os.environ`/`litellm.*` 的 `cli.py:128-206`，始终坚持 `LlmCredentialBundle` + `ConfigSnapshot` + `spawn` 子进程隔离；迁出 `cli.py:1827-1940`（`skill eval`）与 `agent/query.py:457-520` 终端强耦合。

---

## 2. 历史 ADR 回溯与 Tauri v2 风险兜底

核查 `docs/research/native-gui-options.md` 与 `ADR-0001/0002/0003`：当年选用 PySide6 源于全面禁止 WebView 与本地 HTTP 的产品硬约束。Stage 0 须新增正式 ADR 取代 `ADR-0001/0002/0003`、修订 `ADR-0004` 与 `ADR-0013`。

**四平台全覆盖（D6）必须提前落实的 3 项防线**：
1. **Linux（Debian 13.6 amd64/arm64）WebKitGTK**：构建镜像新增 `libwebkit2gtk-4.1` / `libgtk-3` / `libayatana-appindicator3`；预置 `WEBKIT_DISABLE_DMABUF_RENDERER=1` GPU 降级兜底；补充 Wayland/X11 与 IBus/Fcitx5 中文输入法冒烟验收。
2. **Windows x64 便携包 WebView2**：启动前置检测 Evergreen WebView2，缺失时弹出清晰离线引导与官方安装包指引。
3. **300–500 页大 PDF 回读内存防线**：严禁整本 PDF 交 WebView 渲染，沿用后端按页按需输出图片/文本块 + 前端虚拟滚动加载。

---

## 3. 前后端通信架构与 Stage 0 冻结契约（支撑双线并行）

### 3.1 架构选型：Tauri v2 Rust 壳 + Python 本地 Sidecar Daemon
- **进程生命周期**：Rust 使用 `tauri-plugin-single-instance` 与 `TrayIcon`；拉起 `ultrakb-daemon --port 0 --parent-pid <pid>`，经临时握手文件获取 `{port, pid, version}` 并探活 `/api/v1/health`。Windows 绑定 Job Object（`KILL_ON_JOB_CLOSE`），Linux/macOS 探活 `parent-pid`；退出前调用 `POST /api/v1/runtime/shutdown`（`wait | stop`）安全回收全部 `spawn` 子进程。
- **端口与零泄露鉴权**：仅监听 `127.0.0.1:0`；Rust 生成 256-bit 随机 `ULTRAKB_API_TOKEN` 经环境变量/stdin 注入；注册 Rust 自定义协议 `ultrakb-asset://` 反向代理图片/PDF页/图谱/Deck 二进制流并自动附加 Bearer Token，杜绝 URL query 泄露密钥。

### 3.2 统一实时事件协议（`ultrakb.runtime.event.v1`）与持久化对账

针对原 `runtime/tasks.py:420`（`Queue(maxsize=128)` Lossy Contract）高负载可能丢事件的隐患，确立 **“SSE 实时推送状态 + 持久化库/收据对账诊断”** 双保险：

- **传输端点**：`GET /api/v1/runtime/events`（SSE，由 `runtime/event_bus.py` 维护单调 `seq` 与环形缓存，支持 `Last-Event-ID` 断线续传）。
- **标准载荷契约（Stage 0 冻结，供 Track A/B 并行对齐）**：

```json
{
  "schema": "ultrakb.runtime.event.v1",
  "seq": 1042,
  "ts": "2026-11-24T10:00:00Z",
  "type": "task.updated | unit.stage | unit.page_completed | unit.diagnostic | unit.heartbeat | unit.finished | chat.delta | chat.tool_call | chat.final | watch.updated | log.entry",
  "kb_id": "kb_xxx",
  "task_id": "task_xxx",
  "source_id": "src_xxx",
  "stage": "acquiring | parsing | indexing | compiling_summary | compiling_pages | publishing",
  "progress": { "current": 4, "total": 10, "unit": "pages", "percent": 40 },
  "diagnostic": {
    "code": "ghost_wikilinks_stripped",
    "severity": "auto_repaired | soft_warning | hard_error",
    "message": "自动剥离 3 个未定义双链，已保留原文字",
    "target_path": "wiki/concepts/foo.md",
    "repair_action": "stripped_brackets",
    "recoverable": false,
    "suggested_action": "none | retry_page | retry_item | configure_parser | configure_capacity"
  },
  "usage": { "prompt_tokens": 12400, "completion_tokens": 1850, "calls": 6 }
}
```

- **对账规则**：前端收到 `unit.finished` 或 SSE 重连后，拉取 `GET /api/v1/runtime/tasks/{task_id}` 与 `GET /api/v1/runtime/sources/{source_id}/diagnostics` 以 SQLite/收据持久化记录为准，确保 `auto_repaired` / `soft_warning` / `deferred_pages` 零漏报。

### 3.3 新增 Sidecar 核心 API 路由（Stage 0 冻结清单）

| 路由模块（各 `< 400` 行） | 核心端点 |
|---|---|
| `ultrakb/daemon.py` | Sidecar 启动握手、动态端口、Token 中间件、父进程看护 |
| `ultrakb/api_runtime_router.py` | `POST /api/v1/runtime/tasks/import-local`（零拷贝路径/目录/URL）、`POST /api/v1/runtime/tasks/{id}/stop`、`POST /api/v1/runtime/tasks/{id}/retry`、`POST /api/v1/runtime/sources/{source_id}/retry-pages`（单页补跑）、`GET /api/v1/runtime/sources/{source_id}/diagnostics`、`GET /api/v1/runtime/events`（统一 SSE）、`POST /api/v1/runtime/shutdown` |
| `ultrakb/api_connections_router.py` | 模型连接测试与预设模板、解析器 Provider（MinerU / Docling / VLM-OCR / 本机 LibreOffice）探活与配置、校验严格度（`lenient`/`strict`）读写 |
| `ultrakb/api_admin_router.py` | 批量移除预览、损坏 KB 无打开诊断与缺失 `-wal/-shm` 一键恢复、原文引用核对（`answer_citations.py`） |

---

## 4. React 19 前端信息架构与页面设计（D5 定稿）

- **工程位置与技术栈**：独立目录 `desktop-tauri/`（不污染 `ultrakb/` Python wheel）；**Tauri v2 + React 19 + TypeScript + Vite + Tailwind CSS + Radix/shadcn + TanStack Query + Zustand**；渲染栈采用浏览器原生 `markdown-it` + `KaTeX` + `Mermaid.js` + `Shiki`。
- **7 大核心工作区**：
  1. **顶部全局栏 + KB 切换器**：切换/新建/原生目录打开/损坏 KB 一键诊断修复 + 实时任务状态胶囊徽标（运行/自动修复/警告/待补页/失败）。
  2. **概览仪表盘**：资料与 Wiki 统计、模型与解析器状态灯、拖拽快速导入区、待补全衍生页快捷入口。
  3. **容错导入任务中心（核心亮点页）**：
     - 原生文件/目录选择器与窗口拖放（零拷贝传路径）+ 批量 URL 导入；
     - 逐文档展开流水线进度条 + 15s 心跳与实时 Token/调用消耗；
     - **诊断与自动修复检视器（Diagnostic Inspector）**：按 `已自动修复 / 软警告 / 待补衍生页 / 失败` 分组展示可读中文说明与 `suggested_action`；
     - **粒度化一键重试**：勾选失败文档或单篇内未完成的衍生页，直接复用已验收检查点补跑；并集成目录监听（`NativeWatch`）与待办队列标签页。
  4. **Wiki 浏览、编辑与内嵌图谱**：三栏布局（分类目录 + 分屏 Markdown/KaTeX/Mermaid 编辑器 + 来源/双链/反链/人工编辑冲突 Diff 面板）；将 `ultrakb/templates/graph.html` 组件化迁入前端，点击节点直达编辑。
  5. **对话工作台**：历史会话管理、流式回答 + 折叠工具轨迹 + 出处徽章、右侧原文核对抽屉（按页按需加载 PDF/文档快照）、聚焦单文档提问、`ChatOutbox` 忙碌自动排队。
  6. **Lint 健康检查与创作工作台**：结构/语义 Lint 与预览修复；Deck HTML 沙箱 `<iframe>` 内嵌实时预览与 Skill 导出。
  7. **设置中心**：全局默认 / 本库覆盖三态继承、模型预设与连通测试、**导入严格度模式（`lenient` 默认 / `strict`）**、**可插拔文档解析器配置（内置轻量 / MinerU / Docling / VLM-OCR / 本机 LibreOffice 探测）**、折叠高级容量配置。

---

## 5. 四平台打包分发与 PySide6 退役计划（D6 定稿）

1. **打包形态**：**Tauri Bundler + 裁剪版 PyInstaller `onedir`（置于 `bundle.resources`）**。
   - 复用 `packaging/desktop/desktop.spec` 与 `.github/workflows/desktop-build.yml`（Rust 1.95.0 + CPython 3.12.13 + 4 个 editable `vendor/` SDK）。
   - 剔除 `PySide6-Essentials`/`shiboken6`、`ultrakb/rendering/assets`（Node+MathJax+Merman）与私有 LibreOffice 捆绑（包体直降 250MB+），显式锁定打包合规的 `libsqlite3 >= 3.51.3`。
2. **四平台交付产物**：
   - Windows x64：NSIS/MSI 安装包 + Portable ZIP（含 Evergreen WebView2 检测与离线引导）；
   - macOS arm64：`.dmg` / `.app`；
   - Linux Debian amd64 & arm64：`.deb` / `.AppImage`（含 WebKitGTK 依赖声明与 GPU 降级兜底）。
3. **PySide6 退役闸门**：四平台全量验收（含导入容错回归、大 PDF 回读、冻结包启动与开源许可/SHA256 清单核验）全部通过后，在 2.0.0 GA 正式删除 `ultrakb/desktop/`、`ultrakb/rendering/` 与 Qt 依赖。
