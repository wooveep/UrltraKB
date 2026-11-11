# 本地 SDK 来源与发行基线

四个 SDK 是仓库内普通源码依赖，开发、CLI、桌面和 API 共享同一份本地
`litellm`。编译、Agent、PageIndex 和 ChatIndex 共用任务运行时；新文档索引使用
ConDB。自动会话记忆和检索路由仍由后续任务接入。

| 目录 | 分发名 / 导入名 | 本地版本 | 上游提交 | 许可证 |
| --- | --- | --- | --- | --- |
| PageIndex | pageindex / pageindex | 0.3.0.dev3+urltrakb.19 | 9ad54122bbd519cec8913198e2d63cff92781c1e | MIT |
| ChatIndex | ictree / ctree | 0.1.0+urltrakb.4 | 7df2c9208db6f113f85a6c09295bec7f0f2114e7 | Apache-2.0 |
| ConDB | pageindex-condb / contextdb | 1.0+urltrakb.8 | 62da030426b3eee96a77b464e7007cdf8530c42e | Apache-2.0 |
| LiteLLM | litellm / litellm | 1.87.2+urltrakb.4 | 1296275dc52d9f4e05696380735037fbb841fcc3 | MIT |

每个目录的 `UPSTREAM.json` 记录原文件 SHA-256、选定与排除范围、实际纳入文件、
新增/修改/删除的本地补丁。包内 `_urltrakb_source.json` 同时进入 editable 和 wheel，
用于识别分发版本和来源提交。清单自身不参与自我摘要；根源码导出清单覆盖它。

2026-10-16 核对 PageIndex `.13` 清单时，发现 `8b85bcb7` 已提交的两个物理页文件
仍记录中间补丁哈希。逐项对照上一份匹配清单的源码及该提交的最终差异后，补齐
`page_index.py` 和 `physical_sections.py` 的哈希与审计说明。该次清单修正没有修改
SDK 源码、依赖版本、解析器或内容策略，也不要求重建已有索引。

PageIndex `.14` 将完整请求准入交给注入的共享模型执行器；目录提取、验证、
修正和节点摘要按原文范围缩小，最终导航描述逐层归约。UltraKB 独立保存已收到
响应、已验证目录、节点摘要及原始页/图片，发布回滚不会删除这些检查点。
可选描述失败保留 pending 状态和完整核心索引。此次改变不修改冻结原文和
内容定位策略，仍接受 `.13` 已验证的索引包，避免因请求预算变化要求重建付费索引。
外部依赖版本保持不变，根依赖和锁文件精确跟随本地 `.14` 包。

LiteLLM v1.87.2 的审核 sdist SHA-256 为
`36b172cf8824bed6ae17fb8031a021c8bb2046014303c2220045868f1230690a`。
该 sdist 与固定标签的 `litellm/` 内 2,742 个文件逐字节一致，模型表等资源无差异。
完整保留 SDK 子树及其可达 Proxy 辅助模块；排除顶层 enterprise、Proxy extras、
服务工作区和独立服务 CLI。ChatGPT 与 GitHub Copilot provider 源码保持原样。

PageIndex `.7` 增加运行时注入、托管输入根与封存读取；内容策略仍沿用 `.5`。
ConDB `.3` 提供无损文档树、严格会话检索转换及可组合事务；ChatIndex `.2` 保留
完整检查点，并按用户角色生成检索树。新增 SDK 源码补丁须提升相应
本地版本；当前 PageIndex `.8` 恢复注入调用的并发门，LiteLLM `.3` 修复 Anthropic 流式用量合并，
ChatIndex `.3` 与 ConDB `.4` 仅同步 LiteLLM 精确依赖。打包版本不等于内容策略版本，不能单凭版本变化要求付费重建旧索引。

## 安装

UltraKB 应用的 Python 范围为 `>=3.12,<3.14`，对应主库所需的 SQLite 连接配置 API。
独立 SDK 保留各自支持范围，实际 SQLite 构建另由运行时门槛验证。
OpenAI `2.44.0`、Agents SDK `0.17.3`、
tiktoken `0.13.0`、Jinja2 `3.1.6`、PyYAML `6.0.3` 和 dotenv `1.2.2` 保持固定。
前三包使用 `poetry-core==2.4.1`，LiteLLM 使用 `uv_build==0.11.8`。

```sh
uv sync --frozen --extra dev --extra desktop --extra api
uv run python scripts/local_vendors.py
```

pip 安装需同时提供四个本地包，不依赖安装顺序或 `--no-deps`：

```sh
pip install -e ./vendor/PageIndex -e ./vendor/ChatIndex -e ./vendor/ConDB -e ./vendor/LiteLLM -e ".[desktop,api,dev]"
```

## 构建与验证

```sh
uv build vendor/LiteLLM --out-dir dist
uv build vendor/PageIndex --out-dir dist
uv build vendor/ChatIndex --out-dir dist
uv build vendor/ConDB --out-dir dist
uv build --out-dir dist
uv run python scripts/verify_vendor_artifacts.py --dist dist
uv export --frozen --format requirements-txt --no-dev --no-emit-project --no-emit-package pageindex --no-emit-package ictree --no-emit-package pageindex-condb --no-emit-package litellm --no-hashes --output-file /tmp/ultrakb-wheel-constraints.txt
uv venv /tmp/ultrakb-wheel-check
uv pip install --python /tmp/ultrakb-wheel-check/bin/python --constraint /tmp/ultrakb-wheel-constraints.txt --find-links dist dist/ultrakb-*.whl
uv pip check --python /tmp/ultrakb-wheel-check/bin/python
LITELLM_LOCAL_MODEL_COST_MAP=True /tmp/ultrakb-wheel-check/bin/python scripts/verify_vendor_install.py --wheel
```

根 wheel 依赖四个独立 vendor wheel；根 sdist 和提交源码导出包含全部 vendor 源码、
许可证、模板、配置、模型表和构建清单。开发/冻结构建校验当前 checkout 的导入路径及
源码摘要；安装包校验实际分发版本、来源身份与资源，不把 site-packages 错判为源码树。

以下为最初本地 SDK 引入时的验证基线；本轮整合结果另记于文末。

| 验证边界 | 已执行证据 |
| --- | --- |
| 当前短文编译 | 本地记录 HTTP 服务，实际编译入口写出摘要 |
| 普通问答 | 实际 run_query 入口返回模型回答并保留证据范围说明 |
| Agent 工具与流式回答 | 真实 Agents SDK、LiteLLM、read_file 往返、流式事件与 usage |
| ConDB 兼容 | 实际 tools、缓存块、文本、认证异常及 OpenAI/Anthropic usage |
| 来源清单 | 修改、删除、添加及嵌套 Git 元数据均被拒绝 |
| wheel / sdist | 五包构建成功；四 SDK 运行文件、原许可证及 2,914 个 vendor 源文件逐字节核对 |
| 干净安装 | Linux / CPython 3.12.13，按锁文件约束安装 123 个包（含测试工具），依赖检查通过；脱离 checkout 重跑 7 项 SDK 测试通过 |
| wheel 资源与 provider | 实际读取 ConDB YAML、加载 Jinja 模板及 LiteLLM 模型表；ChatGPT/Copilot chat 和 Responses 模块可导入，不执行订阅登录 |
| PyInstaller 收集 | 固定 6.22.2 / hooks 2026.7；四包资源与递归元数据可收集，ctree/contextdb 的 4/33 个模块可加载 |
| 仓库回归 | 全量 pytest：1994 通过、44 跳过；ruff 通过；mypy 检查 310 个源码文件通过；Standards / Spec 审查均无发现 |

2026-10-06 执行上述验证。回环测试可复制 `tests/test_vendor_sdk.py` 和 `tests/conftest.py`
到仓库外，在装有固定 pytest/pytest-asyncio 的 wheel 环境运行，避免源码目录遮蔽已安装包。
仓库内验证命令：

```sh
uv run pytest tests/test_vendor_sdk.py tests/test_vendor_packages.py tests/test_local_pageindex.py tests/test_desktop_source.py
```

原始第三方源码通过摘要核对，
不统一格式化；新增 UltraKB 脚本和测试遵守根 lint，vendor 的行为补丁通过实际接口测试。
OpenKB 原有 800 行约束不变。LiteLLM `.2` 已实现离线初始化、请求隔离和缺失 usage 保真；统一执行政策由 OpenKB 执行器负责。
全量运行出现 9 条上游警告（异步日志清理及 Pydantic 弃用），保留为后续运行时整合基线。
这里只记录实际 SDK/源码/发行验证，不代表 Windows 或 Debian 完整桌面发行已验收。

## LiteLLM 离线与冻结验证

本地模型表附带 `_urltrakb_model_table.json`，加载时核对 SHA-256。未知模型不推测上下文容量，固定表价格不标为实时价格。默认无网络导入、dotenv、遥测或预置回调。请求显式传入凭据、端点、超时及 `num_retries=0,max_retries=0`；上层持有重试政策。

开发和 wheel 环境可运行 `tests/test_litellm_policy.py` 与 `tests/test_vendor_sdk.py`；前者在新进程禁止 socket 联网并放置诱饵 `.env`，后者通过实际回环 HTTP 验证 SDK 及 Agents。冻结发行必须包含四个包的数据、元数据、模型表及身份摘要；执行 `scripts/verify_vendor_install.py` 核对资源。Windows/macOS 订阅登录和实际冻结发行需对应平台人工验证。

LiteLLM `.2` 验证（2026-10-06）：开发与独立 wheel 环境分别通过 28 项真实 SDK/传输测试（含无网导入、部分回执、取消与关闭、双端点、共享客户端请求绑定），独立环境 127 个包依赖兼容；四 SDK wheel/sdist 及根源码包通过来源、许可和文件摘要核对。mypy 与 ruff 通过，Standards / Spec 复核无遗留发现。

## 任务模型执行政策

编译通过 `ultrakb/llm_execution.py`，在 KB 租约取得后由 `ExecutionContext` 冻结角色模型、凭据和政策。默认所有角色继承 `model`；可选 `conversation_model`、`retrieval_model` 只覆盖模型名，共享同一凭据与端点。运行中编辑配置只影响新任务。API key 在快照中缺失时，API key 认证路径在发送前失败，不能读取之后加入的环境或 SDK 全局 key；订阅登录、工作负载身份和本地 Ollama 保留 SDK 自有认证路径。

KB 的 `model_policy` 可设置 `max_calls`（默认 `null`，无固定总上限）、`concurrency`（5）、`retries`（2）、`backoff`（0.25 秒）及可选 `deadline_seconds`。计数跨角色、修复和重试共用。文档索引同时遵守已有 `concurrency` / `IndexConfig.max_concurrency`，实际并发不会超过任一限制。普通 completion 的网络重试只有执行器负责，首次发送就关闭 SDK 自动重试；没有可观察 HTTPX 发送的失败不自动重试，也不声称传输观测完整。取消或过期后保留已花费的用量和收到的响应，过期执行不能发布迟到结果。

PageIndex `.17` 保留原始编号、父范围及逐分片定位恢复，并增加独立节点校验和摘要的
有界批处理。`IndexConfig.node_batch_size` 默认 8，可设为 1 恢复逐节点；该调度设置不进入
内容身份。逐节点回执和精确已付费响应继续复用，目录续写保持串行。

PageIndex `.18` 区分标题定位与父章节归属，按原文位置排除同页邻节，并统一中文编号的定位与纠错接收。物理页导航细分耗尽时保留已验证父节点；根导航质量失败时保留完整原文范围，显式报告粗粒度导航。预算、取消及非质量错误仍终止执行，不升级外部依赖或改变已有成功索引的内容身份。

容量、调用次数、上下文配额、文件接入、转换与调度的清单见
[默认容量与执行限制](default-limits.md)。发送预算与已处理资料数量分别展示，
发送次数不用于估算导入完成百分比；当前 `model_policy` 不在全局配置继承白名单中。

账本区分逻辑调用、发送尝试、父调用与 operation/stage/prompt version，只保存模型/政策摘要，不保存请求正文或凭据。HTTPX 观察更新同一条发送记录；应用缓存命中与供应商缓存 token 分开。Agent、PageIndex、ChatIndex、技能及幻灯片生成通过各自窄协议使用同一执行器与主库请求账本。生成计划、已接受模型成果和产物发布具有独立的耐久边界；恢复沿用原始知识输入与累计预算。CLI、桌面 worker 和 HTTP 调用同一共享用例。

Agent answers use `ManagedAgentModel` with Agents SDK `ModelRetrySettings`.
The SDK retains responsibility for tool execution and replay safety. Every
attempt uses the task budget and disables underlying retries from the first
send. Raw streaming usage is preserved separately from SDK compatibility
counts, and stream cleanup completes before application leases are released.

## 新版知识库与文档索引

新建知识库在 `.ultrakb/kb.sqlite` 声明 `ultrakb.context-kb` 版本 2、库身份和运行代次。
共享应用入口在建表、恢复、写入和模型调用前拒绝旧库及未知格式，不迁移旧数据。
重新导入原始资料需要显式新建库；新版库内部的历史来源、知识修订和产物引用继续保留。

UltraKB 运行时通过共享主库的存储适配器访问文档、会话和确定性知识导航树。
三类树共用 ConDB 存储，保留独立身份和内容策略。ready 文档索引及完整构建结果
独立提交，后续编译或知识发布失败不会撤销它们。输入通过托管清单物化，
不存在运行时每来源独立的 `context.sqlite` 或整库发布副本。

独立 SDK 仍可使用 `IndexLocation` / `ConDBPageIndexStorage` 创建显式索引包。
导出时关闭连接、checkpoint 并核对 SQLite 完整性；包内 `index.json` 声明相对位置与修订归属，
封存后客户端和 SQLite 都拒绝修改，读取不会重新调用模型或重建丢失缓存。
搬移后按包的新位置解析输入；重编译沿用已保留的处理结果，重新处理才采用新策略。
显式包不是 UltraKB 运行时第二主库。完整知识库的移动或备份应使用
`ultrakb storage backup` / `restore`，不可复制活跃主库单文件。


2026-10-06 整批整合验证（实施票 108–115）：

- 当前共 2,193 项测试。全量运行后修复测试夹具和版本断言，再定向重跑所有失败模块；
  固定 LibreOffice 26.2.6.3 运行时补跑全部 44 项原先缺少环境而跳过的 Office 测试。
  最终全部当前测试均有通过记录，没有遗留自动验证失败或环境跳过。
- 新入库/历史生命周期/只读/格式边界、块/幻灯片与来源/打包针对性复核 66 项通过；
  另2项工作索引符号链接逃逸检查通过；ruff 和 mypy（320 个源码文件）通过。
- 独立 wheel 环境安装 123 个锁定依赖，依赖检查通过；脱离 checkout 执行 160 项
  真实 SDK、任务预算/取消、Agent、PageIndex、ChatIndex、ConDB 及文档生命周期测试通过。
- 四 SDK 的 wheel/sdist 和根源码包核对资源、原许可证、版本和 2,927 个 vendor 源文件；
  无网导入、诱饵配置隔离及固定模型表均在开发和 wheel 环境覆盖。
- Standards 和 Spec 两路审查无遗留发现；已修复缺失定位种类绕过范围校验、托管输入
  与文档身份错配、去重命中后的失败清理误删原有索引三项问题。

仍需对应平台和人员执行的验证：私人订阅登录、真实供应商质量/成本基准、Windows/macOS
桌面及正式冻结安装包验收；R04 的人工页质量验收仍由原票跟踪。此次自动化成功不代替这些门槛。
上游 PyPDF2/Pydantic 弃用和 LiteLLM 异步日志清理警告仍可观察，未将其隐藏。

2026-10-07 审查修复验证（实施票 108–115）：

- Anthropic 原生流式事件按请求累积 usage，末帧只有输出计数时保留首帧的输入及缓存计数。
- PageIndex 默认与注入客户端共用文档并发限制；同步索引阶段使用独立线程池，保留任务上下文，
  取消时等待在途工作退出，避免绕过限制或与 SDK 默认线程池相互等待。
- 缺失 API key 的任务在实际传输前拒绝之后加入的环境或 SDK 全局 key；认证校验不依赖正文分类。
  Azure AI、Azure 和 Databricks 报告实际选择的认证方式，保留 SDK 工作负载身份及订阅认证。
- 以基线 `e524309d4` 加本次修复的暂存源码快照验证，避免工作区其他未提交改动混入交付。
  Ruff 通过，mypy 检查 320 个源码文件通过；两路复核结果为 Standards 0 项、Spec 0 项。
- 快照全量回归 2,201 项通过；隔离目录缺少预置桌面渲染及 CFB 辅助程序的 20 项，
  补齐固定运行资产后全部通过。合计 2,221 项自动测试均有通过记录，包含真实 LibreOffice 转换，
  没有遗留自动验证失败或环境跳过。
- 快照构建的独立 wheel 环境通过 133 项实际 SDK、认证、usage、并发、预算和取消回归；
  123 个锁定依赖兼容。四 SDK 的 wheel/sdist、根源码包、原许可证及 2,928 个 vendor 源文件
  通过逐字节核对；没有升级外部依赖。

执行时整个工作区的联合回归为 2,243 通过、1 失败。失败项
`test_pending_import_preserves_current_compile_warning_after_readback` 源于另一组未提交的
编译计划校验改动：畸形计划已标记为失败，旧断言仍预期完成；本次修复的隔离快照中该测试通过。
该组编译器改动未纳入本次修复提交。


LiteLLM `.4` 保留 DeepSeek Chat Completions 的 `image_url` 消息块，修复原转换器把图片消息降为文本的行为。
OCR jobs 使用独立的固定 HTTPX 传输；识别侧不复用主模型 Key。ChatIndex `.4`、ConDB `.8`、
PageIndex `.19` 只更新对这份本地 SDK 的精确依赖，既有导航补丁保持其原有行为。
