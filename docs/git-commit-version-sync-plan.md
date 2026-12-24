# 以 Git 提交为同步身份的版本与增量修改方案

## 需求目标

`python-api-test-generator` 和 `biz-flow-doc-generator` 不再按分支建立版本关系。两个 Skill 都以业务仓库的一个完整 Git 提交 SHA 作为源码版本，版本检查、生成、验收、发布和增量比较都围绕“上次提交 → 本次提交”进行；分支名只说明代码当前从哪里检出，不再决定读取哪份源码，也不再作为版本锁、候选或验收回执的绑定条件。

这样调整的原因是生成物最终要随业务提交进入主线。只要目标提交的 Git 对象存在于本地，无论它来自功能分支、合并后的主线提交、cherry-pick 后的新提交，还是 detached HEAD，都可以作为目标。当前只有 `qa/conf/config.yaml` 工作区模式依赖分支映射；单仓模式已经按提交固定源码，可作为实现参照。

### 唯一同步身份

| 对象 | 同步身份 | 不再参与身份判断的信息 |
| --- | --- | --- |
| 业务源码 | 业务仓库完整提交 SHA；内容指纹只用于判断影响范围 | 业务分支名、当前检出分支、分支尖端、提交是否在某个分支历史中 |
| 测试仓快照 | 测试仓当前已提交 `HEAD` 的完整 SHA、已提交的仓库映射摘要 | 测试仓分支名、是否 detached HEAD |
| 工具与证据契约 | 领域 schema、宿主协议、adapter、Skill 版本 | 不变 |

目标提交的确定规则统一为：

1. 调用方给出 `--target <service>=<完整SHA>`（`python-api`）或 `--commit <完整SHA>`（`biz-flow`）时，只校验它是业务仓库内存在的提交对象。
2. 未给出时，在命令开始时把对应业务仓库的当前 `HEAD` 解析一次为完整 SHA，随后冻结；生成期间 `HEAD` 或分支再变化不改变本次目标。
3. 目标提交缺失、不可解析或同一仓库给出不同目标时，报告具体服务和原因后停止，不自动 fetch、不借用其他引用，也不按分支推断替代目标。

身份统一使用完整提交 SHA，不用短 SHA、tag 或分支名。若用户给出 tag 或短 SHA，先解析并固定到完整提交 SHA，后续门禁只比较完整 SHA。

**提交号是版本，内容摘要决定增量。** 提交号用于回答“这份文档和测试针对哪份源码”；`source_digest`、`source_fingerprint`、逐入口/逐模块摘要用于回答“换了提交后哪些内容真的变了”。即使新提交的树内容与旧提交相同，新提交仍是新版本：不能判为 `up_to_date`，仍要完成该版本的验收并写入新提交号；但未变化的内容不需要重复分析或重写。`biz-flow` 当前 `comparison.reuse=none` 的语义不变，本方案不新增跨包复用。

保留现有边界：只读取已提交快照，工作区、暂存区、未跟踪文件只作诊断；不自动 fetch、checkout、提交、合并或 push；两套版本文件、锁、回执和发布事务继续各归其域。测试仓内取材提交的祖先校验保留，它验证测试仓资产出自已提交历史，与业务分支无关。

## 涉及改动的服务

| 模块 | 改动点 | 复用能力 |
| --- | --- | --- |
| 核心 QA 工作区（[qa_workspace.py](../src/toolkit/core/qa_workspace.py)） | 从映射中移除 `branch`；`Workspace` 绑定改为测试仓提交与映射摘要；允许测试仓任意分支或 detached HEAD；业务提交解析只校验完整 SHA 对象存在，去掉分支尖端和 `merge-base` 归属判断。 | 现有已提交配置读取、仓库路径与别名校验、映射摘要、Git 对象解析和缓存。 |
| `biz-flow` 版本、发布与验收（[workspace.py](../src/toolkit/biz_flow_doc_generator/workspace.py)、[cli.py](../src/toolkit/biz_flow_doc_generator/cli.py)） | `Scope` 去掉 `branch`、`latest/historical` 模式和 `--require-head`；目标在准备时固定为提交 SHA；发布与验收只复核测试仓快照、冻结输入和目标对象；版本锁服务条目、manifest 工作区绑定、总览中的“业务分支”、对外绑定字段同步去掉分支；`clean` 的运行归属按项目、仓库与服务判断；删除 `apply_branch`。 | 现有候选、两次 `verify`、六项门禁、交互复核、版本锁与回滚事务。 |
| `biz-flow` 增量与影响（[cli.py](../src/toolkit/biz_flow_doc_generator/cli.py) 的 `_source_comparison`、`_review_baseline`、`_review_changes`） | 增量基线直接取同一仓库、同一服务上次已验收的 `source_commit`，不再按 `entry.branch` 过滤；`review-changes` 和影响报告以“上次验收提交 → 本次目标提交”的实际 diff 计算，不要求两提交存在祖先关系。 | 现有逐入口内容比对、`comparison.impact`、变更核对报告、`review-changes` 和缺失基线时的保守退化。 |
| `python-api` 目标与版本检查（[version_sync.py](../src/toolkit/python_api_test_generator/version_sync.py)、[target_generation.py](../src/toolkit/python_api_test_generator/target_generation.py)、[cli.py](../src/toolkit/python_api_test_generator/cli.py)） | 删除 `workspace_targets` 中的分支尖端/历史校验、`_verify_heads` 的分支漂移校验和 `latest/historical` 判定；未指定目标时只解析一次业务仓 `HEAD`；候选保存的目标 SHA 在发布时只复核对象与树摘要；`version-check` 输出去掉 `target_branch`。 | 现有目标固定、候选、`publish-update` 的旧版本/文件摘要/输入复核、`version-check` 的提交三方比较。 |
| `python-api` 生成状态与增量（[baseline.py](../src/toolkit/python_api_test_generator/baseline.py)、[api_generation.py](../src/toolkit/python_api_test_generator/api_generation.py)、[business.py](../src/toolkit/python_api_test_generator/business.py)） | 工作区版本锁和候选绑定去掉分支；`init` 去掉 `--branch`，首次登记工作区增加 `--workspace`；生成状态的 `source` 只保留 `commit` 与 `source_digest`，不再写当前检出分支 `ref`；`_commit_paths` 继续按两个提交做 diff。 | 现有模块/接口/用例指纹、`incremental` 跳过未变模块、候选复核、发布锁和回滚。 |
| 下游 E2E 消费者（[e2e/biz_flow.py](../src/toolkit/python_api_test_generator/e2e/biz_flow.py)） | 随 `read_accepted` 返回值去掉 `source_branch`，E2E 的验收绑定按新结构比较；旧绑定不匹配时重新绑定，不读旧字段补齐。 | 现有 `recheck`、文档发现和独立 E2E 的提交绑定。 |
| 规范 Skill、默认提示词与发布（[python-api SKILL](../skills/python-api-test-generator/SKILL.md)、[biz-flow SKILL](../skills/biz-flow-doc-generator/SKILL.md)、各自 `references/`、[release.py](../scripts/release.py)） | 删除“同名分支”“最新/历史模式”“`--require-head`”等说明，改为提交冻结和提交间增量；更新版本管理、集成、离线协议、增量、分析策略、示例及 npm 载荷。 | 现有版本同步、共享图规范同步、发布检查和 Skill 测试。 |
| 测试 | 用隔离 Git 仓库覆盖非当前分支提交、主线合并提交、detached HEAD、提交缺失、生成期间 HEAD 前进、同内容新提交、跨分支增量、旧格式拒绝和发布回滚。 | 现有 Git 夹具、候选与验收测试、双仓发布测试。 |

`biz-flow-doc-generator` 与 `python-api-test-generator` 仍各自维护唯一版本文件，不新增第三套状态。单仓模式、单仓 biz-flow 读取器和 `biz_flow_single._check_source` 的“S 到 D 仅文档变化”规则保持原样；它们本来就按提交工作。

## 验收要点

| 场景 | 预期结果 |
| --- | --- |
| 目标提交只存在于另一条分支，当前检出的分支或 detached HEAD 与它无关 | 只要提交对象存在于本地，`version-check`、`biz-flow` 发现/准备和 `python-api` 生成都接受该完整 SHA，不再报“不属于本地分支”。 |
| 功能分支合入主线产生新的合并提交 | 可以直接以合并提交作为目标；旧提交的文档/测试不会冒充覆盖新提交，生成物最终绑定新提交 SHA。 |
| 未指定目标 | 命令开始时把业务仓 `HEAD` 解析为完整 SHA 并冻结；之后业务仓 `HEAD` 或分支前进，不使已准备候选或验收失效。 |
| 目标提交对象在准备后被清理或不可解析 | 发布/验收拒绝并报告服务与 SHA；不自动 fetch，不改用其他分支或 HEAD 的提交。 |
| 生成期间业务仓切换分支、提交或变成 detached HEAD | 不影响已冻结目标；不触发分支漂移门禁。 |
| 测试仓出现新的提交、已提交映射变化、候选文件被改动或验收输入摘要变化 | 仍按现有门禁阻止发布/验收，保留原锁并给出恢复动作；测试仓分支名本身不参与判断。 |
| 新提交与旧提交树内容相同（rebase、合并等产生新 SHA） | 仍是新目标，不返回 `up_to_date`；需要针对新提交完成验收/发布，未变化的入口或模块可继续按内容指纹跳过重写。 |
| 增量基线提交不是目标的祖先（rebase、cherry-pick、并行分支合并） | 直接比较基线提交到目标提交的实际文件差异，正常给出影响范围；不要求 `merge-base` 等于基线。 |
| 增量基线提交在本地缺失或无法解析 | 不声称“无变化”，不跳过分析或生成；报告无法比较并按完整范围处理，保留现有基线。 |
| `biz-flow` 的文档与版本锁已绑定新提交，`python-api` 仍绑定旧提交 | `version-check` 分别报告 `target_commit`、`biz_commit`、`test_commit`，给出更新测试的动作；不读取分支推断版本。 |
| 旧配置仍含 `branch`，或旧版本锁、候选、manifest、E2E 绑定含分支字段 | 明确拒绝为不支持的旧格式，不静默忽略、不转换、不判 `up_to_date`；由操作员在运行时之外归档后重建。 |
| 总览、版本检查输出、验收读取结果 | 不再出现“业务分支”段落或 `target_branch`、`source_branch`、`branch_tip`、`target_drift`、`target_mode` 等身份/门禁字段；`target_commit`、`source_commit`、`head_commit` 保留。 |
| 已有单仓模式与 biz-flow 单仓读取 | 行为不变；仍按固定提交读取已提交文档和锁，不读取工作树。 |

## 业务执行顺序

### 1. 冻结目标版本

```text
用户请求生成、更新或版本查询
  ↓
读取测试仓当前已提交 HEAD 与其 qa/conf/config.yaml
  ├─ 映射缺失、含 branch 或为旧格式 → 报告不支持并停止
  └─ 有效 → 读取 repositories（服务 → 业务仓）
        ↓
按服务确定目标提交
  ├─ 显式给出完整 SHA → 校验本地存在该提交对象
  ├─ 未给出 → 将业务仓当前 HEAD 解析一次为完整 SHA
  └─ 不是提交对象、不是完整 SHA 或同仓目标冲突 → 报告并停止该范围
        ↓
冻结目标 SHA、仓库与映射摘要，交给后续检查或生成
（不检查分支名，不检查提交属于哪个分支）
```

### 2. 按提交比较增量并更新业务文档

```text
请求 biz-flow 更新
  ↓
读取该服务上次已验收的 source_commit = S，本次目标 = T
  ├─ 无基线 → 完整分析，报告无基线
  ├─ S 无法解析 → 报告无法比较，按完整范围分析
  └─ S 有效 → git diff S..T + 逐入口内容/注册/依赖比对
        ↓
列出受影响入口、变更核对项和无法判定项
  ↓
discover → 确认分类 → prepare（冻结 T）→ 分析 → collect
  ↓
check → 连续两次 verify → accept
  ├─ 测试仓快照、映射、冻结输入或候选内容变化 → 拒绝发布，保留原锁
  ├─ 目标提交对象已不存在 → 拒绝发布
  └─ 均通过 → 发布绑定 T 的文档与版本锁，不检查业务仓分支或 HEAD
```

基线始终是版本锁中同一仓库、同一服务的上次验收提交；不因当前检出分支改变而换成其他分支的验收记录。新提交仍按当前契约重新验收，内容未变只减少分析范围。

### 3. 生成并发布 Python API 测试

```text
请求 Python API 生成或更新
  ↓
version-check 比较：上次测试提交 S、biz-flow 验收提交、本次目标 T
  ├─ 版本、验收、协议、Mock 与测试封印一致 → up_to_date，不写文件
  └─ 需要更新 → 在候选中冻结 T、测试仓提交与全部输入
        ↓
确认 T 的 biz-flow 完整验收（必要时先走第 2 步）
  ↓
按接口/模块指纹生成测试与数据
  ├─ 未变模块 → 跳过重写，保留已审核内容
  ├─ 手改、未确认删除、缺证或输入冲突 → 阻塞，保留原资产
  └─ 通过 → publish-update
        ↓
复核测试仓快照、候选封印、T 的提交对象与树摘要
  ├─ 任一变化 → 拒绝发布并保留原锁
  └─ 一致 → 发布并写版本锁，不检查业务仓分支或 HEAD
```

### 4. 升级已有项目

```text
新版运行时读取旧配置、版本锁、候选或回执
  ↓
发现 branch、target_mode 等旧字段
  ├─ 明确报旧格式不支持，不自动改写、不读取为有效输入
  └─ 操作员在运行时之外归档旧锁、旧生成物和本机回执，保留人工资产
        ↓
将 qa/conf/config.yaml 更新为新格式（去掉 branch）并提交
  ↓
按新版初始化（python-api 首个工作区服务使用 --workspace）
  ↓
重新生成/验收，写入不含分支的新版本锁
```

旧版本不因源码 SHA 未变而被判为 `up_to_date`。不新增一次性转换 CLI 或双版本运行；恢复旧工程时按现有规则成套恢复旧工具和旧资产。

实施顺序建议：先改核心工作区和两域的数据结构/读取器，再改 `biz-flow` 的发布与增量，再改 `python-api` 的目标、生成与发布，最后同步 Skill、npm 载荷和测试。只修改提示词不够，必须同时更新运行时门禁和实际安装包。

## 外部契约变更清单

无 HTTP 接口变更。CLI 与持久化工件有以下调用方可见变化：

| 入口或工件 | 功能描述 | 变更类型 | 具体变更 |
| --- | --- | --- | --- |
| `qa/conf/config.yaml` | 测试仓的服务映射 | 删除字段 | 删除顶层 `branch`；只保留 `active_environment` 与 `repositories`。含 `branch` 的旧映射明确拒绝，不能静默忽略。 |
| `devflow python-api init` | 登记工作区服务 | 修改参数 | 删除 `--branch`；新增 `--workspace`，用于首次创建工作区映射。已有新版已提交映射时自动按工作区登记；既无 `--workspace` 又无映射时仍为单仓模式。 |
| `devflow python-api generate`、`version-check` | 选择源码目标 | 修改参数与输出 | 删除 `--require-head`；省略 `--target` 时取一次业务仓 `HEAD` 的完整 SHA，显式 `--target service=SHA` 不再校验分支归属或祖先关系；输出去掉 `target_branch`。`version-check` 仍只读。 |
| `devflow biz-flow discover/check/prepare/review-changes` | 选择源码目标 | 修改参数与输出 | 删除 `--require-head`；省略 `--commit` 时取一次业务仓 `HEAD`；显式 `--commit` 只要求完整提交对象存在；删除 `target_mode`、`source_branch`、`branch_tip`、`target_drift`，保留 `target_commit`、`head_commit`、`head_drift` 等提交字段。 |
| `devflow biz-flow` 的版本锁 | 记录已验收服务 | 修改结构 | `services.<service>` 去掉 `branch`；保留 `repository`、`source_commit`、`run_id`、`primary_service`、`document_hashes`、`sources_hash`。 |
| `biz-flow` 运行清单、候选与验收读取结果 | 冻结任务和向上下游交接 | 修改结构 | `workspace` 去掉 `branch`、`target_mode`；保留 `project_commit`、`configuration_digest`、仓库、服务与 `published_inputs`。`read_accepted` 返回值去掉 `source_branch`；下游 E2E 按新结构复核绑定。 |
| `biz-flow` 总览 Markdown | 展示已验收版本 | 修改正文 | 去掉“业务分支：…”一行，只保留 `Git 版本：<完整SHA>`；主服务总览和同仓其他服务总览同步。 |
| `python-api` 版本文件与生成状态 | 记录测试版本和增量输入 | 修改结构 | 版本文件的 `workspace` 绑定改为 `{project, commit, mapping_sha256}`，`repositories` 记录不再写 `branch`；生成状态与设计规则的 `source_snapshot` 去掉 `ref`，只保留 `commit`、`source_digest`。 |
| 版本号 | 拒绝旧格式并标识新契约 | 提升版本 | `python-api` 领域 schema 6→7、版本文件 schema 1→2、业务生成状态 schema 2→3；`biz-flow` 领域 schema 11→12、宿主协议 5.2→5.3；adapter 6.8.0 不变。Skill 版本与 npm 载荷同步重新生成。 |

所有旧格式工件（含 `branch` 的配置、版本锁、候选、manifest、E2E 绑定）按当前不兼容升级规则拒绝，不提供双读或自动迁移。`commit`、`tree_digest`、`source_fingerprint`、证据片段 SHA-256 等现有内容证据继续保留。

## 实施记录

本地已按本方案落地以下改动（未提交、未 push，原工作区已有的大量未提交改动未纳入本次整理）：

- 核心工作区：`qa/conf/config.yaml` 删除 `branch` 并拒绝含旧字段的映射；`Workspace.binding()` 只含 `commit` 与 `mapping_sha256`；`source_commit` 接受本地存在的完整提交 SHA，未指定目标时取当前 `HEAD`，不再按分支尖端或祖先关系筛选；测试仓支持任意分支与 detached HEAD。
- `biz-flow`：`Scope` 删除 `mode`，删除 `--require-head` 与 `apply_branch`；版本锁、manifest、总览、`read_accepted` 去掉分支字段；增量基线与变更核对按同一服务上次验收 `source_commit` 的实际差异计算。领域 schema 11→12，宿主协议 5.2→5.3。
- `python-api`：`init` 用 `--workspace` 首次登记工作区并删除 `--branch`；删除 `--require-head` 与 `_verify_heads`；版本文件 schema 1→2，生成状态业务 schema 2→3，领域 schema 6→7；生成状态 `source` 与设计规则 `source_snapshot` 不再写 `ref`；`version-check` 不再输出 `target_branch`。
- Skill 与载荷：两个 Skill 的 `SKILL.md`、默认提示词、版本/增量/集成/离线协议/验证等参考与示例已同步，Skill 版本为 biz-flow 6.11.0、python-api 2.2.0；已通过 `scripts/release.py` 重新生成 npm 载荷并确认与规范目录内容一致。
- 验证：`python -m pytest -q` 通过（34 passed、24 subtests passed）；`python scripts/check_skill_update.py` 通过（23 passed、20 subtests passed）；`python -m compileall -q src/toolkit src/test` 与 `git diff --check` 通过；`python scripts/generate_python_api_example.py` 可复现。

用户已删除本机不再保留的领域测试文件，本记录未恢复或重写这些文件。保留的领域测试修改仅覆盖新接口；完整 `-m "not mermaid and not integration"` 领域回归未能在当前精简后的测试目录中执行。

## 三方组件改动清单

无三方组件改动。
