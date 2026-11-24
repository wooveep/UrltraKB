---
status: accepted
---

# 文档解析采用可插拔分层架构并解绑基础包内置 LibreOffice

UltraKB Release 2.0.0 在 `ultrakb/parsing/` 建立统一的 `DocumentParser` Provider 抽象、能力声明（`ParserCapabilities`）与分层自动降级链；桌面基础安装包不再捆绑私有 LibreOffice 运行时，改为内置轻量零重型依赖解析层开箱即用，并支持按需接入外部高精度解析/OCR Provider 或探测本机已安装的 LibreOffice。

此决定修订 [ADR-0013](0013-bundle-office-layout-runtime.md) 中“随正式桌面应用捆绑隔离的 LibreOffice 排版运行时”的分发决策，在保留 [ADR-0015](0015-office-layout-snapshot-through-pdf.md) 固定版式阅读扩展能力的同时，回归 [ADR-0012](0012-office-parsing-without-external-runtime.md) 不强绑重型外部运行时的轻量基线。

## 分层解析与降级策略

- **默认内置轻量层（开箱即用）**：
  - 文本型 PDF 使用内置 `pymupdf`（可选叠加 `pymupdf4llm` 增强多栏与表格 Markdown 提取）；
  - Word / PowerPoint 使用 `markitdown` 与原生嵌入式图片提取（`python-docx` / `python-pptx`）；
  - Excel 延续按工作表独立单元处理（`workbooks/` + `openpyxl` / `xlrd`）；
  - Markdown / TXT / HTML / URL 保留并放宽编码与网页提取兜底。
- **可选增强 Provider（按需启用）**：通过统一 `DocumentParser` 协议接入本机 `local_libreoffice`（自动探测用户系统安装）、远程 `mineru_api`、`docling_serve` 与 `vlm_ocr` 等服务，覆盖学术双栏、复杂公式、固定版式分页与扫描件高精度 OCR。
- **自动降级与异常隔离**：当增强 Provider 不可用、超时或输出不符合预期（如非 `%PDF-1.7`）时，自动降级回内置轻量层并记录 `auto_repaired` / `soft_warning` 诊断；全扫描且未配置 OCR 的 PDF 直接保留原件入库为 `RETAINED_ONLY`，标记 `recoverable=True` 供配置 OCR 后一键补跑。

## 取舍

放弃在默认桌面便携包中内置百兆级私有 LibreOffice，显著降低四平台安装包体积、消除跨平台运行时构建与字体打包维护负担；需要 Office 固定版式分页快照的用户可通过本机安装的 LibreOffice 或 `docling_serve` 等增强 Provider 按需获得完整能力。

契约定义与路由矩阵见 [Release 2.0.0 核心导入层容错化方案](../release2.0.0/01-core-ingest-resilience.md)。
