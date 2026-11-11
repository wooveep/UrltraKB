# PDF 识别与继续

OCR 将原始 PDF 的扫描正文转写为可检索文字，图片理解生成带来源和不确定性的视觉描述。
主模型、OCR 和图片理解分别配置。新建库时可逐项跳过；全部跳过也可以保存原件并创建空知识库。
2026-11-11 起按可选能力接入和业务链路验收，不再以 OCR 精度或 CPU 批处理差异作为本期阻塞项。
当前的开关、导入、索引编译、阅读、问答和继续验证见 [业务链路记录](validation/issue-165-business-chain.md)；
既往质量测量及平台、真实服务的实测范围保留在 [历史开发证据](validation/issue-165-development.md)。

## 配置

知识库设置支持独立的 `ocr` 和 `vision` 对象，CLI `settings` 和 HTTP 配置接口共用相同的校验。
默认值为 `ocr.mode=off`、`vision.enabled=false`。`ocr.backend` 只选择 `local_light` 或 `cloud_full`。
在线 OCR Key 与完整 jobs 端点成对保存；修改端点后不会把旧 Key 绑定到新服务，也不会借用主模型 Key。
`vision.source=reuse_main` 是明确选择，并仍需单独通过发送合成图片的能力验证。

本地首版固定 RapidOCR 3.4.0、ONNX Runtime 1.23.2 和 PP-OCRv4 中英文模型；模型、字典、字体及运行时按摘要记录。
它擅长清晰单列正文；无法确认的表格、公式和顺序保留缺口。主程序不安装这些引擎依赖。

```bash
ultrakb recognition cpu-status
ultrakb recognition install-cpu --python /path/to/standalone-cpython-3.12.13/bin/python3.12
ultrakb recognition cpu-self-check
ultrakb recognition export-cpu cpu-profile.zip
ultrakb recognition import-cpu cpu-profile.zip
```

安装需要 `uv` 与独立 CPython 3.12.13；Windows 从源码安装另需离线 Rust 工具链构建进程 Job launcher。
可用 `--wheelhouse DIR` 在不访问软件源的情况下安装，依然逐份核对锁文件摘要。
离线包包含私有 Python、标准库、引擎、模型和字体，导入会校验平台、文件摘要并实际自检。已有环境不被覆盖。
源码安装和 frozen 桌面都可明确选择解释器或导入同平台包；普通导入、读取、重启不会安装或下载。
CPU 分发目前只有 Debian amd64 的实测证据，其他平台需要分别验收。

## 暂停、阅读和继续

物理页完整清点后，原生可靠正文、OCR 转写、视觉描述和缺口分别保存。空 OCR 输出不能证明空白。
低墨占比也只能筛出候选页；只有 RGB 像素全白、原始图片在任意方向均未被下采样且没有非白矢量标记时，
才可自动证明无需正文。浅色、小标记或无法确认的高分辨率扫描会保留必要缺口。
扫描件或分类未决的 PDF 只要仍有必要正文缺口，就暂停索引和编译；混合文档允许带明确缺口继续。
图片描述不会成为原文摘录或原始表格数值的支持。原图、原页、原件和历史识别修订保持可读。

桌面资料的“更多 → PDF 识别、配置与继续”提供预览。CLI 和 HTTP 使用相同的固定预览：

```bash
ultrakb --kb-dir /path/to/kb recognition preview SOURCE_ID > preview.json
ultrakb --kb-dir /path/to/kb recognition continue preview.json
ultrakb --kb-dir /path/to/kb recognition read REQUEST_ID
```

HTTP 为 `POST /api/v1/recognition/preview`、`POST /api/v1/recognition/continue` 和
`GET /api/v1/recognition/{request_id}`，均需要原有 Bearer 认证。取消会等待清理完成。

可选择补缺口、切换路线补缺口、明确重交 unknown、重新识别全部、仅继续索引编译、仅收集已知任务资产、仅本地重解析。
预览绑定原件修订、当前目标、知识发布版本、设置和知识库 generation；过期后需刷新。
重复执行同一预览返回同一结果。发现附件和目录监视默认推迟付费识别，须明确继续。
已知云 job 使用原始端点查询，unknown 保留已花额度且不会自动重交。

查看持久诊断可运行 `ultrakb --kb-dir /path/to/kb recognition read REQUEST_ID --diagnostics`，
或使用带认证的 `GET /api/v1/recognition/{request_id}?kb=ALIAS&diagnostics=true`。
桌面预览窗口的“诊断与恢复”页显示相同记录：操作、执行轮次、尝试、模型／OCR 额度、固定目标和最后保存切点。
详细轮次与尝试各显示最近 20 条，并给出总数和截断标记；旧的 unknown 不会因列表截断而消失。
诊断和桌面预览只读本地记录，不整理遗留轮次、不取云结果或启动模型。活动恢复轮的详情暂时显示忙碌，
已公开的历史识别正文仍可正常阅读。建议操作须重新核对固定预览后明确确认；查看本身不会继续任务。

支持的原生存储前驱只有 schema 39／writer 1，可读取历史内容；写入前需明确运行 `ultrakb storage upgrade`。
升级只改变 schema 和能力声明，事务提交保持原件及历史标识不变。普通打开不升级，不支持 v1／JSON catalog 自动迁移。
恢复备份会改变 generation，使旧预览和旧执行权限失效；恢复过程不会查询云任务或启动 OCR。

## 离线开发验证

源码开发环境可用已安装的 CPU profile 生成固定语料并验证十个单页布局案例：

```bash
python scripts/verify_pdf_recognition_cpu.py --profile /path/to/cpu-profile --output /path/to/new-evidence-dir --layouts
```

脚本先写入 36 份 PDF、62 个物理页及独立答案和摘要清单，再运行 CPU 识别；输出目录必须尚不存在。
它禁止网络访问，不安装引擎，最多运行十次 OCR、零次图片理解、五分钟。
表格、公式、多栏和不可读扫描必须保留缺口，清晰合成界面逐项核对关键事实。
这些案例保留为既有离线回归；本期以接入后的业务链路能否运行作为验收重点，不继续优化识别精度。
完整业务链路的可重复验证命令及真实 CPU 冒烟检查见业务链路记录。
