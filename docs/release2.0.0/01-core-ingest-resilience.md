# 01. 核心导入层容错化与可插拔解析改造方案

> 对应总方案：[README.md](./README.md) · 配套前端架构：[02-tauri-desktop-refactor.md](./02-tauri-desktop-refactor.md)  
> 涵盖已定稿决策：**D2（默认 `lenient` + `strict` 开关 + 部分发布）**、**D3（可插拔分层文档解析）**、**D4（SQLite v2 + CAS 演进与兼容）**

---

## 1. 问题本质：对比 `VectifyAI/OpenKB` 的过严校验根因审计

上游开源版 `VectifyAI/OpenKB`（`main@ff54396`）奉行 **Best-Effort + 自动降级修复 + 单条隔离**；本地 UltraKB（`dev-1.2.0`）则演化为 **Fail-Closed + 零容忍强契约 + “全有或全无”发布门禁**（生产环境真实失败案例见 `docs/real-llm-production-fixes-2026-10-14.md`）。

### 1.1 高频阻断点全量清单

| 编号 | 模块与精确位置 | 当前严格校验行为 | 导致的体验问题 |
|---|---|---|---|
| **E1** | `ultrakb/agent/compile_delivery.py:117-162`<br>`ultrakb/compilation_report.py:25-27`<br>`ultrakb/application/storage_compilation.py:337`<br>`ultrakb/storage/knowledge_preparation.py:59-60` | 只要任意 1 个概念/实体页生成失败，`unfinished` 非空 → `report.require_complete()` 抛 `CompilationIncomplete` → `prepare_revision` 硬拒收 | **级联失败放大器**：Summary 与 9/10 衍生页均成功，仅因 1 个实体失败导致整篇文档发布归零 |
| **E2** | `ultrakb/agent/summary_protocol.py:16-112, 200-326`<br>`ultrakb/agent/page_response.py:21-75, 221-290` | Pydantic `ConfigDict(extra="forbid", strict=True)`，拒绝多余字段、code fence、重复 JSON key、`section.id` 偏差或空内容 | 常见商用/本地模型轻微格式漂移即触发报错，且仅 1 次修复机会 |
| **E3** | `ultrakb/agent/compile_plan.py:29-178, 241-284`<br>`ultrakb/agent/partition_planning.py:40-110` | 明确“never discard items”：多余字段、`create` 撞已有 slug、`update`/`related` 目标不存在、实体 `type` 越界（与 `page_delivery.py:95-98` 自动回退 `"other"` 自相矛盾）、分区 `coverage` 漏 1 个节点均整份拒收 | 一条规划项小瑕疵废掉整篇文档的知识抽取 |
| **E4** | `ultrakb/agent/link_registry.py:163-243`<br>`ultrakb/agent/link_resolution.py:10-285` | LLM 写出白名单外的 `[[wikilink]]` 时触发多轮全目录 LLM 消歧，消歧格式错 2 次或超容直接抛 `PageResponseError` | 额外消耗大量 Token 且因一个次要双链炸掉整页 |
| **E5** | `ultrakb/agent/page_figures.py:16-40, 95-108`<br>`ultrakb/agent/page_delivery.py:71-92`<br>`ultrakb/agent/source_excerpts.py:207-267`<br>`ultrakb/agent/page_updates.py:144-307` | 强检 `source_ranges` / `covered_ranges` 枚举、正文未登记图片路径、`[[original:ID]]` 独占顶层行、更新 `base_sha256` 与 `preserved_fragments` 字面计数 | 中小模型或长文更新时极易命中块编辑/引文格式失败 |
| **E6** | `ultrakb/storage/checkpoint_store.py:181-182, 396-411` | `repair_used=1` 持久化在 SQLite 检查点中；请求指纹微变即抛 `compile_request_changed` | **手动重试死锁**：用户点击重试立刻撞 `compile_repair_exhausted` 再次失败 |
| **E7** | `ultrakb/application/model_connections.py:299-302`<br>`ultrakb/agent/compile_capacity.py:29-32`<br>`ultrakb/execution_budget.py:42-66`<br>`ultrakb/runtime/worker.py:686-710` | 桌面任务强要求通过合成 tool-call 探针（失败设 `halt=True`）；自定义兼容模型进入编译规划/长文分段因容量未知抛 `ContextCapacityError`；把所有 repair 提示词计入准入容量 | 第三方网关/私有模型极难跑通；单点错误导致整批 `halt=True` 中断 |
| **E8** | `ultrakb/office/convert.py:30-85`<br>`ultrakb/text_encoding.py:93-148`<br>`ultrakb/import_text.py:171-328`<br>`ultrakb/url_ingest.py:166-317`<br>`ultrakb/inputs.py:90-150`<br>`ultrakb/recognition/policy.py:13-20` | Office 强绑私有 LibreOffice 输出 `%PDF-1.7` 无回退；非 UTF-8 强制字节无损往返；CJK 重复字符启发式误杀；URL 仅支持 PDF/HTML 且 `Content-Length` 偏差即删文件；`mtime` 变动抛 `InputChanged`；全扫描/无法解析 PDF（`scan_only`/`unresolved`）缺 OCR 直接暂停阻断 | 异构真实文档、网盘同步目录、无私有 LibreOffice 环境高频报错 |
| **E9** | `ultrakb/frontmatter.py:115-229`<br>`ultrakb/storage/import_candidates.py:56-66`<br>`ultrakb/mutation.py:641-674`<br>`ultrakb/storage/database.py:51-91, 304-307` | 存量人工页非标 YAML 阻断新文档导入；并发基线推进无自动 rebase；单次回滚异常写 `needs-repair.json` 锁死整库；SQLite 缺 `-wal/-shm` 拒开 | 单个历史瑕疵或异常波及整个知识库可用性 |

---

## 2. 三级校验模型（D2 定稿）

引入全局可配置、单 KB 可覆盖的 `ValidationPolicy`，**默认 `lenient`（宽松容错）**，保留 **`strict`（严格审计）** 开关：

```python
class ValidationSeverity(str, Enum):
    HARD_ERROR = "hard_error"       # 仅限底层硬不变量：路径穿越/软链逃逸、文件不存在、加密/0页损坏、XXE、连续401、ENOSPC、用户取消
    AUTO_REPAIRED = "auto_repaired" # 自动修复后继续，不抛异常
    SOFT_WARNING = "soft_warning"   # 降级或局部跳过，不阻断主流程

@dataclass(frozen=True)
class DiagnosticItem:
    code: str                   # 如 ghost_wikilinks_stripped / parser_fallback_markitdown / page_deferred
    severity: ValidationSeverity
    stage: str                  # acquiring / parsing / indexing / compiling_summary / compiling_pages / publishing
    message: str                # 面向用户的可读中文说明
    target_path: str | None     # 涉及的文件或衍生页路径
    repair_action: str | None   # 已执行的自动修复动作说明
    recoverable: bool           # 是否支持一键补跑
    suggested_action: str       # none | retry_page | retry_item | configure_parser | configure_capacity
```

### 2.1 `lenient`（默认）vs `strict` 行为矩阵

| 校验项 | `lenient`（默认）行为 | `strict` 行为 |
|---|---|---|
| **LLM JSON / Summary 协议** | 关闭 `extra="forbid"`；剥离 code fence + `json_repair`；`summary-parts-json` 失败降级抽取 `text` 拼接或回退纯 Markdown，记 `auto_repaired`/`soft_warning` | 严格 Schema 校验 |
| **Compile Plan** | 丢弃单条畸形 item；`create`↔`update` 按磁盘实态自动纠偏；未知实体 `type -> "other"`；剔除不存在 `related`；缺 `reading_locations` 回退 `SourceSearch`；整份计划失败则仅发布 Summary（记 `plan_skipped`） | 计划项异常报错 |
| **Wikilink 校验** | 先精确+归一化匹配，未命中直接剥离括号保留纯文本（`ghost_wikilinks_stripped`）；多轮 LLM 消歧改为显式高级开关（默认关闭） | 严格白名单与消歧 |
| **Excerpt / Figure / Update** | 无效 `[[original:ID]]` 退回原文；未登记图片转占位文本并告警；`page_updates` 失败自动回退“保留人工正文 + 追加新来源小节”安全合并，绝不破坏人工编辑 | 保持块级严格断言 |
| **单页生成失败** | 跳过失败页并写入持久化 `deferred_pages` 账本，**不阻断主文档发布**（终态 `PARTIAL_PUBLISHED`） | 抛 `CompilationIncomplete` |
| **连接探针 / 容量 / 预算** | 未经探针仅提示不阻断，非工具模型自动降级 `json_object`/文本；未知模型容量使用可配置保守默认窗口（64k/128k + `cl100k_base`）；仅测主请求容量，超限自动滑窗分段 | 保持强探针与已知容量门禁 |
| **编码 / URL / 预检 / 变更** | 编码回退 `utf-8/gb18030/replace`；CJK 重复改为告警；URL 支持任意受支持扩展名并容忍 `Content-Length` 偏差 + 指数退避重试；`InputChanged` 短间隔重试 3 次；全扫描 PDF 缺 OCR 先入库为 `RETAINED_ONLY` | 严格无损预检 |
| **存量 Frontmatter / 并发** | 非标 YAML 用 `yaml.safe_load` 重建规范块保留原字段；基线推进自动执行 1 次增量 rebase，仅真正人工冲突页进待审区，其余页照常发布 | 阻塞等待人工审阅 |

---

## 3. 可插拔分层文档解析架构（D3 定稿）

为兼顾 **Tauri 桌面包轻量化（解绑百兆级私有 LibreOffice）** 与 **复杂学术/扫描文档高保真上限**，在 `ultrakb/parsing/` 建立统一的 **`DocumentParser` Provider 抽象与路由链**。

### 3.1 统一抽象接口

```python
@dataclass(frozen=True)
class ParserCapabilities:
    provider_id: str                 # builtin_light | local_libreoffice | mineru_api | docling_serve | vlm_ocr
    extensions: tuple[str, ...]      # 支持的扩展名
    supports_layout_pdf: bool        # 是否产出固定版式逐页回读坐标
    supports_ocr: bool               # 是否具备扫描页/图像 OCR 能力
    requires_network: bool

@dataclass(frozen=True)
class ParsedDocument:
    markdown: str                    # 规范化正文 Markdown
    pages: tuple[ParsedPage, ...]    # 可选逐页结构（供大 PDF 按页回读与引用定位）
    assets: tuple[ExtractedAsset, ...] # 提取的图片/图表资产
    layout_mode: str                 # "fixed_layout" | "structured_markdown" | "fallback_text" | "retained_only"
    provider_id: str
    diagnostics: tuple[DiagnosticItem, ...]

class DocumentParser(Protocol):
    capabilities: ParserCapabilities
    def is_available(self, config: ParserConfig) -> tuple[bool, str | None]: ...
    def parse(self, source_path: Path, *, options: ParseOptions) -> ParsedDocument: ...
```

### 3.2 分层路由与自动降级链

| 文档类型 | 默认内置轻量层（零重型依赖，开箱即用） | 可选增强 Provider（按需配置/本机自动探测） | 异常兜底（永不中断批次） |
|---|---|---|---|
| **文本型 PDF** | `builtin_pymupdf`（保留现有 `pymupdf`，可选叠加 `pymupdf4llm` 增强标题/多栏/表格 Markdown 提取） | `mineru_api` / `docling_serve`（学术双栏/复杂公式） | 局部页抽取异常记 `soft_warning`，保留成功页继续编译 |
| **扫描 / 复杂图文 PDF** | 复用现有 `recognition/` 文本层分析：图文混合走 `ready_with_gaps`；全扫描且未配 OCR 时直接入库 `RETAINED_ONLY` | `vlm_ocr`（Mistral OCR / Qwen-VL / Gemini / 兼容视觉端点）或 `mineru_api` / `docling_serve` | 单页 OCR 失败局部跳过并登记 `recoverable=True`，支持后续配好 OCR 一键补跑 |
| **Word / PPT（`.docx`/`.pptx`/`.doc`/`.ppt`）** | `builtin_office_light`：`markitdown` + 原生嵌入式图片抽取（`python-docx`/`python-pptx`） | `local_libreoffice`（探测本机已安装 LibreOffice 时可选启用，**基础安装包不再捆绑**）或 `docling_serve` | 增强 Provider 不可用/非 PDF 1.7/失败时自动降级回内置轻量层并记 `auto_repaired` |
| **Excel（`.xlsx`/`.xls`）** | 保留 UltraKB 现有按工作表独立单元处理（`workbooks/` + `openpyxl`/`xlrd`） | — | 单工作表失败隔离，不影响同一工作簿其余工作表 |
| **Markdown / TXT / HTML / URL** | 保留并放宽现有编码/HTML/trafilatura 链路（支持任意受支持格式 URL 与 BS4 兜底） | — | 编码有损替换或弱提取记 `soft_warning`，继续入库 |

---

## 4. 存储内核演进与部分发布机制（D4 定稿）

保留并演进 UltraKB 的 **SQLite v2（schema v40 → v41）+ CAS Blob** 核心存储，确保无缝兼容 `dev-1.2.0` 既有知识库，同时完成 5 项关键改造：

1. **双层状态归属清晰分离**：
   - **跨 KB 批调度控制面**：归 `TaskManager`（`~/.config/ultrakb/desktop/tasks/` + 收据 JSON）；批次仅在用户停止 / `ENOSPC` / 连续 401 鉴权失败时 `PAUSED`，单文档失败绝不中断批次。
   - **单 KB 文档数据面**：在 KB SQLite 扩展 `ukb_compile_records` / 新增 `ukb_ingest_diagnostics` 与 `ukb_deferred_pages` 表（schema v41 增量迁移，向下兼容 v40 自动升级），持久化每篇文档的终态（`SUCCEEDED` / `SUCCEEDED_WITH_WARNINGS` / `PARTIAL_PUBLISHED` / `RETAINED_ONLY` / `FAILED` / `SKIPPED`）、完整 `DiagnosticItem[]` 以及待补衍生页清单。
2. **解除 `knowledge_preparation.py:59` 整篇发布死锁**：
   - 将 `compile_outcome.unfinished` 拆分为 `blocking_unfinished` 与 `deferred_pages`；仅 `blocking_unfinished` 非空才阻止发布。
   - 阶段解耦：原件入库即持久（Stage 1）→ Summary 生成即可发布（Stage 2）→ 衍生页单页隔离提交，失败页记入 `ukb_deferred_pages`。
3. **修复 `checkpoint_store.py` 重试锁死**：
   - 将 `repair_used` 绑定至单次 `attempt_id`（每轮手动/系统重试拥有独立修复配额），彻底消除重试即撞 `compile_repair_exhausted`。
   - `compile_request_changed` 改为仅失效该步缓存并重算，复用其余已完成步骤。
4. **解除 `needs-repair.json` 全局熔断与 `-wal/-shm` 拒开死锁**：
   - 单文档/同步计划回滚异常仅隔离该文档，不再写全局 `needs-repair.json` 锁死整库只读与导入。
   - 针对用户迁移/网盘同步导致缺失 `-wal`/`-shm` 协调文件的情况，保留检测提醒，在打开/诊断入口提供**一键无损一致性校验与安全恢复**（`PRAGMA integrity_check` + 重建协调文件），避免直接拒开。
5. **SQLite 运行时锁定**：Sidecar 冻结打包时强制捆绑满足 `>= 3.51.3`（支持 `SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE`）的 `libsqlite3`，彻底隔离宿主机系统库差异。
