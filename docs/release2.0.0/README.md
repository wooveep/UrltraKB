# UltraKB Release 2.0.0 改造总方案（已定稿）

> **状态**：Approved（已完成全部 7 项架构与产品决策定稿）  
> **基线分支**：`dev-1.2.0`（`3f84da57`，351 commits，627 Python 文件 / 106,539 行）  
> **目标分支**：`release/2.0.0`（前置先 `git stash` 当前 10 个未提交改动，从干净 `dev-1.2.0` 切出，并在 `docs/.gitignore` 放行 `docs/release2.0.0/`）  
> **对标开源基线**：`VectifyAI/OpenKB`（`main@ff54396`）

---

## 1. 改造目标与背景

UltraKB 2.0.0 聚焦解决当前 `dev-1.2.0` 版本的两大核心瓶颈：

1. **核心导入层容错化（终结高频报错中断）**：  
   借鉴上游 `VectifyAI/OpenKB` 的 Best-Effort 宽容机制，保留 UltraKB 的底层安全与版本化存储优势，建立 **三级校验模型（默认 `lenient`，保留 `strict` 开关）**、**阶段解耦部分发布（`PARTIAL_PUBLISHED`）**、**可重置检查点修复配额** 与 **可插拔分层文档解析架构（`DocumentParser` Provider）**，彻底消除单页/单文件小瑕疵阻断整篇或整批导入的痛点。
2. **页面与桌面端重构为 Tauri v2**：  
   在独立 `desktop-tauri/` 目录基于 **Tauri v2 + React 19 + TypeScript + Vite + Tailwind + Radix/shadcn** 重构桌面工作台，通过本地 **Python Sidecar Daemon（FastAPI REST + 统一 SSE + `ultrakb-asset://` 鉴权代理）** 复用现有 `application/` 与 `TaskManager` 多进程隔离能力，四平台验收通过后在 2.0.0 GA 正式退役 PySide6（17,516 行）与 `ultrakb/rendering/` 静态 PNG 渲染链。

---

## 2. 文档目录索引

- **[01-core-ingest-resilience.md](./01-core-ingest-resilience.md)**：核心导入层过严校验全量审计、OpenKB 对比、三级校验与部分发布设计、**可插拔分层文档解析（`DocumentParser` Provider）** 架构与 SQLite v2 扩展方案。
- **[02-tauri-desktop-refactor.md](./02-tauri-desktop-refactor.md)**：展示层解耦清单、Tauri v2 + Python Sidecar 通信与统一事件契约（`ultrakb.runtime.event.v1`）、React 19 工作台信息架构、四平台打包与历史 ADR 更新。

---

## 3. 已拍板决策汇总（Decision Log）

| 编号 | 决策主题 | 最终定稿方案 |
|---|---|---|
| **D1** | **总体改造策略与节奏** | **双线并行**：先完成 **Stage 0 契约冻结**，随后 **Track A（核心容错 + Sidecar 服务化）** 与 **Track B（Tauri v2 + React 前端 MVP）** 同步并行推进，待四平台验收后退役 PySide6。 |
| **D2** | **核心校验与容错策略** | **默认宽松（`lenient`）+ 保留严格开关（`strict`）**：自动修复 JSON/规划/双链/frontmatter 瑕疵；允许 Summary 与成功衍生页先行部分发布（`PARTIAL_PUBLISHED`），失败衍生页进待补队列支持一键局部重试。 |
| **D3** | **文档解析架构选型** | **可插拔分层解析架构**：内置轻量层（`pymupdf`/`pymupdf4llm` + `markitdown`/原生图片提取）开箱即用；抽象统一 `DocumentParser` Provider 接口，按需接入外部 **MinerU / Docling Serve / Mistral OCR / VLM-OCR** 或本机 LibreOffice；基础包解绑私有 LibreOffice；全扫描 PDF 缺 OCR 先入库为 `RETAINED_ONLY`。 |
| **D4** | **底层存储与兼容策略** | **保留并演进 SQLite v2（schema v40）+ CAS Blob**：无缝兼容现有 `dev-1.2.0` 知识库；扩展持久化诊断与 `deferred_pages`；放宽缺失 `-wal/-shm` 的无损恢复引导；Sidecar 锁定自带合规 `libsqlite3 >= 3.51.3`。 |
| **D5** | **Tauri 前端技术栈** | **React 19 + TypeScript + Vite + Tailwind + Radix/shadcn**：在独立 `desktop-tauri/` 干净构建，借鉴 OpenKB Workbench 交互范式与原生 KaTeX/Mermaid，重点打造 UltraKB 的容错诊断与局部重试工作台。 |
| **D6** | **目标平台与旧桌面退役** | **四平台全覆盖（Windows x64 / macOS arm64 / Linux Debian amd64+arm64）**：Windows 做 Evergreen WebView2 检测与离线引导，Linux 预置 WebKitGTK GPU 降级兜底；四平台验收通过后在 2.0.0 GA 正式移除 `ultrakb/desktop/` 与 `ultrakb/rendering/`。 |
| **D7** | **工作区基线与文档管理** | 先 `git stash` 当前 10 个未提交改动，从干净 `dev-1.2.0` 切出 `release/2.0.0` 分支，并在 `docs/.gitignore` 放行 `docs/release2.0.0/` 纳入 Git 管理。 |

---

## 4. 双线并行实施路线图

> 全程严格遵守仓库硬门禁：单 Python 模块 `< 800` 行（`tests/test_file_size.py`）；`application/` 严禁导入入口层（`tests/test_application_boundaries.py`）；所有 Wiki 写入走 `locks.py` / `storage/` 原子边界；Python / JS / Rust 依赖全部精确锁定。

### Stage 0：基线准备与契约冻结（双线同步闸门）
1. **分支与基线准备**：`git stash` 当前 10 个未提交改动 → 基于干净 `dev-1.2.0` 创建 `release/2.0.0` → 在 `docs/.gitignore` 放行 `docs/release2.0.0/` 并提交方案文档。
2. **ADR 治理更新**：新增正式 ADR 取代 `ADR-0001`（无 WebView）、`ADR-0002`（桌面不启本地 HTTP）、`ADR-0003`（无浏览器渲染链），修订 `ADR-0004`（允许部分发布）与 `ADR-0013`（LibreOffice 改为可选插件、基础包解绑）。
3. **冻结前后端共享契约**：
   - `ValidationPolicy`（`lenient` / `strict`）与持久化 `DiagnosticItem` 数据结构；
   - `DocumentParser` Provider 抽象接口与能力声明模型；
   - `ultrakb.runtime.event.v1` SSE 实时事件流 Schema + Sidecar OpenAPI 路由契约（含 Mock Server 规范，使前端可立即基于契约启动并行开发）。

### Track A（核心与后端线）与 Track B（Tauri 前端线）并行推进

| 阶段 | Track A：核心容错 + 解析插拔 + Sidecar 化 | Track B：Tauri v2 壳 + React 19 工作台 |
|---|---|---|
| **M1：核心底座与壳层 MVP** | 1. 落地三级校验（默认 `lenient`）：改造 `compile_plan` / `summary_protocol` / `page_response` / `link_registry` / `page_delivery` / `page_updates`；<br>2. 解除 `CompilationIncomplete` 与 `knowledge_preparation.py:59` 阻断，落地 `PARTIAL_PUBLISHED`、`deferred_pages` 持久化与 `checkpoint_store` 按 `attempt_id` 重置配额；<br>3. 拆分超 780 行边缘文件（`api.py` / `tasks.py` / `config.py`），下沉 `chat_outbox` / `task_status` / `pending_dispatcher` 到 `runtime/`；<br>4. 新增 `ultrakb/daemon.py` 与 `EventBus` 统一 SSE 骨架。 | 1. 初始化 `desktop-tauri/`（Tauri v2 Rust 壳 + React 19/TS/Vite/Tailwind/Radix）；<br>2. 实现单实例、托盘、Sidecar 启停与握手、防孤儿进程（Job Object / `parent-pid`）、`ultrakb-asset://` 鉴权代理、原生文件/目录/拖拽对话框；<br>3. 基于冻结契约与 Mock/真实 Sidecar 搭建全局框架、KB 切换器、容错导入任务中心（含警告面板与局部重试 UI）。 |
| **M2：解析层升级与全闭环联调** | 1. 落地可插拔 `DocumentParser` Provider 架构：内置 `pymupdf`/`pymupdf4llm` + `markitdown`/原生图片提取，接入 MinerU / Docling / VLM-OCR / 本机 LibreOffice 适配器；<br>2. 补齐零拷贝本地导入、`retry-pages`、连接测试、损坏 KB（含缺失 `-wal/-shm`）无损恢复路由；<br>3. 跑通脏文档/非标模型/单页失败真实 LLM 容错回归测试。 | 1. 联调真实 Sidecar 完成 4 大核心闭环：KB 管理、容错导入任务中心（SSE + 持久化对账）、Wiki 三栏阅读/编辑（KaTeX + Mermaid + 双链 + 冲突 Diff）、流式对话与按页按需原文核对；<br>2. 补齐 Lint 修复预览、内嵌组件化图谱（迁移 `graph.html`）、Deck 沙箱预览、Skill 导出、目录监听与设置中心（含解析器与校验严格度配置）。 |

### Stage 4：四平台联调验收与旧桌面退役（2.0.0 GA — 已完成旧栈退役与打包升级）
1. ✅ 已改造 `packaging/desktop/desktop.spec` 仅冻结精简后端 `UltraKBDaemon` `onedir` Sidecar（剔除 `PySide6-Essentials`/`shiboken6`、`ultrakb/rendering/assets` 与强绑私有 LibreOffice，显式校验合规 `libsqlite3 >= 3.51.3`）。
2. ✅ 已更新 `packaging/desktop/Dockerfile`（补齐 Debian 13.6 `libwebkit2gtk-4.1-dev`/`libgtk-3-dev`/`libayatana-appindicator3-dev`/`librsvg2-dev`/`patchelf`）与 `.github/workflows/desktop-build.yml`（接入 Tauri v2 Bundler + 精简 Sidecar 资源打包，覆盖 Windows x64 / macOS arm64 / Debian amd64 / Debian arm64，保留 Windows Evergreen WebView2 与 Linux `WEBKIT_DISABLE_DMABUF_RENDERER=1` 兜底说明）。
3. ✅ 已正式删除 `ultrakb/desktop/`、`ultrakb/rendering/`、`pyproject.toml` 中的 `ultrakb-desktop` 入口及 `PySide6-Essentials`/`shiboken6` 依赖，非 Qt 运行时逻辑已全部收敛至 `ultrakb/runtime/`。
