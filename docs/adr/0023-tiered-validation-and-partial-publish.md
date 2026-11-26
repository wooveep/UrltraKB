---
status: accepted
---

# 导入与编译采用三级校验模型与部分发布机制

UltraKB Release 2.0.0 为文档导入与知识编译引入全局可配置、单知识库可覆盖的 `ValidationMode`（默认 `lenient`，保留 `strict` 开关）与三级 `ValidationSeverity`（`hard_error` / `auto_repaired` / `soft_warning`），并在 `lenient` 模式下允许阶段解耦的部分知识发布（`PARTIAL_PUBLISHED`）与单页粒度局部补跑。

此决定修订 [ADR-0004](0004-separate-source-intake-from-knowledge-compilation.md) 中“首版按整份资料全有或全无提交、不提供部分知识发布模式”的条款；[ADR-0004](0004-separate-source-intake-from-knowledge-compilation.md) 确立的资料接入与知识编译分别报告状态、保留原件和已有成果以及通过 `locks.py` / 事务存储边界保护写入的原则继续有效，并与 [ADR-0019](0019-cloud-pdf-recognition-with-local-failures.md) 的局部失败隔离精神及 [ADR-0021](0021-one-kb-database-and-content-addressed-blobs.md) 的单库存储演进保持一致。

## 三级校验与部分发布规则

- **硬错误最小化（`hard_error`）**：仅限底层安全与物理硬不变量——路径穿越或软链逃逸、源文件不存在、加密或 0 页损坏文件、XXE、连续 401 鉴权失败、磁盘空间不足（`ENOSPC`）及用户主动取消。批次仅在用户停止、`ENOSPC` 或连续 401 时暂停，单文档异常不中断其余文档。
- **自动修复与软降级（`auto_repaired` / `soft_warning`）**：在默认 `lenient` 模式下，LLM JSON/Summary 格式漂移、编译计划单条畸形、白名单外 `[[wikilink]]`、块更新失配、存量非标 YAML frontmatter、非 UTF-8 编码回退及 URL `Content-Length` 偏差均优先自动修复或安全降级，不破坏既有人工编辑，并生成结构化 `DiagnosticItem` 持久化供工作台审阅。
- **阶段解耦与待补账本**：原件入库即持久；Summary 生成即可发布；衍生概念/实体页按单页隔离提交，失败页记入持久化 `deferred_pages` 账本而非阻断整篇发布，文档终态标为 `PARTIAL_PUBLISHED` 并支持一键单页重试。全扫描 PDF 未配置 OCR 时先入库为 `RETAINED_ONLY`，待配置解析/OCR 能力后一键补跑。
- **可重置检查点配额与单库可用性**：检查点 `repair_used` 绑定至单次 `attempt_id`，避免手动重试立即触发 `compile_repair_exhausted` 死锁；单文档回滚异常仅隔离该文档，不再写入全局 `needs-repair.json` 锁死整库。仅缺 `-shm` 时可从现有 `-wal` 重建索引并校验一致性。缺 `-wal` 时引导用户找回原日志或从已验证的备份恢复。

## 取舍

接受在 `lenient` 模式下知识页面分批补全、需维护 `deferred_pages` 与诊断账本的状态复杂度，以终结单页小瑕疵放大为整篇或整批失败的体验痛点；对一致性审计要求极高的场景可通过 `strict` 模式恢复零容忍阻断行为。

详细规则与模块映射见 [Release 2.0.0 核心导入层容错化方案](../release2.0.0/01-core-ingest-resilience.md)。
