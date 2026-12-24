# 业务文档变更核对与增量交付方案

## 需求目标

业务仓 `develop` 前进后再次请求“更新文档”时，Skill 必须能回答三个问题，并且每个回答都有固定提交上的证据：

1. 基线到目标之间，**代码变更点**有哪些？
2. 每个变更点**关联哪些业务入口和文档模块**？
3. 逐项核对后，**哪些文档需要修改、哪些不需要、依据是什么**？

已验收提交与目标提交相同（`up_to_date`）时，同样必须给出“上一次验收相对更早基线的变更核对结论”，不能只回显门禁摘要。

## 现状与问题

### 现有能力

| 能力 | 位置 | 现状 |
| --- | --- | --- |
| 已验收即早退 | `cli.py` `_published` / `discover` / `prepare` / `check` | 目标提交等于已验收提交时返回 `up_to_date`，不扫描、不对比 |
| 增量对比 | `cli.py` `_source_comparison` | 相对基线给出 `added_entry_ids` / `changed_entry_ids` / `deleted_entry_ids`，按入口事实的语义摘要判定 |
| 影响报告 | `cli.py` `_impact_report` | 对范围内每个入口给出 `added` / `entry_changed` / `reachable_source_changed` / `unaffected` / `undetermined`；只报告，不改变派发范围 |
| 文档侧要求 | `references/analysis-policy.md` “增量与完成报告” | 要求报告复用数、重析数和逐入口判定依据 |

### 问题

| 编号 | 问题 | 位置 | 后果 |
| --- | --- | --- | --- |
| P1 | `up_to_date` 输出不含变更核对信息，只回显验收摘要与门禁 | `cli.py` 早退分支 | 模型可以在没有查看任何变更点的情况下宣布“已是最新、无需修改”，且汇报中看不出变更核对发生在哪一轮 |
| P2 | `_impact_report` 是“宁可多报”的保守判定：扫描范围内存在任何非文档文件变化时，未直接命中可达集合的入口均为 `undetermined` | `cli.py` `_impact_report` | 不能作为“文档是否需要修改”的依据；逐入口核对仍要回到模型 |
| P3 | 影响报告以“入口”为轴，没有以“变更文件”为轴的反向视图 | `cli.py` `_impact_report` | 模型无法直接得到“这个文件改了 → 影响哪些入口 → 对应哪些文档”，需要自行反查 |
| P4 | 变更文件按可达集合分类，但没有按模块归并 | `cli.py` `_impact_report` | 无法直接得到“本次需要重新分析哪些文档模块” |
| P5 | Skill 文档没有规定 `up_to_date` 路径的完成报告内容 | `SKILL.md`、`references/verification.md` | 模型自行决定报告什么，容易只报门禁结果 |
| P6 | 没有机器可校验的“变更点 → 文档”核对记录 | 整个流程 | 逐项核对只在模型上下文中发生，事后无法审计“某个变更文件是否被核对过” |

### 不纳入本方案

- 跨包复用上次的分析结果与回执（`comparison.reuse` 保持 `none`）。这涉及证据绑定，是独立课题。
- 自动判断“某个变更不需要改文档”。本方案只提供变更到文档的映射与记录载体，判断仍由模型在固定提交证据上完成并接受门禁。

## 设计

### 1. 新增只读命令 `review-changes`

```text
devflow biz-flow review-changes --project <测试仓根> --service <服务ID> [--commit <SHA>] [--run-id <ID>] [--json]
```

- 基线取版本锁中该服务的 `source_commit`；目标取 `--commit` 或映射分支本地最新提交。
- 目标等于基线时，基线自动回退一级：读取该已验收运行清单中的 `comparison.baseline_commit`，输出“上一次验收所核对的变化”，并以 `baseline_kind=previous_accepted` 标明这是回顾视图。没有更早基线时输出 `baseline_unavailable`，不推断。
- 只读：不写项目文件、不写版本锁、不改任何运行清单状态；结果写入共享状态目录 `~/.local/state/devflow/artifacts/biz-flow/<run>.review.json`，供后续 `collect` 引用。

输出结构（领域 schema 内新增 `comparison.change_review`）：

```json
{
  "baseline_commit": "<40 位 SHA 或 null>",
  "target_commit": "<40 位 SHA>",
  "baseline_kind": "accepted" | "previous_accepted" | "unavailable",
  "changed_files": [{"file": "相对路径", "change": "added|modified|deleted", "doc_only": false}],
  "file_impacts": [
    {
      "file": "相对路径",
      "entry_ids": ["<entry_id>"],
      "modules": ["<module file>"],
      "relation": "reachable" | "outside_reachable" | "non_business"
    }
  ],
  "module_impacts": [
    {"module": "<module file>", "changed_entry_ids": ["<entry_id>"], "undetermined_entry_ids": ["<entry_id>"], "outside_changed_files": ["<file>"]}
  ],
  "undetermined_files": ["<file>"],
  "review_items": [
    {"item_id": "CR-<sha256 前 16 位>", "file": "<file>", "entry_ids": ["<entry_id>"], "modules": ["<module file>"]}
  ]
}
```

判定规则：

- `relation=reachable`：变更文件出现在某入口的 `entry_facts.sources` 中。
- `relation=outside_reachable`：变更文件在扫描范围内，但不在任何入口的静态可达集合中。沿用 `_impact_report` 的保守原则，归入 `undetermined_files`，由模型判断。
- `relation=non_business`：测试目录、构建产物、已提交的 `.devflow-biz-flow.json` 排除项，以及文档后缀（复用 `_IMPACT_DOCUMENT_SUFFIXES`）。必须有源码证据，不能仅凭路径猜测。
- `review_items` 为每个变更文件生成一条，`item_id` 由 `target_commit + file` 的摘要生成，稳定且可去重。

### 2. `prepare` 任务包携带变更核对项

`_freeze_run` 把 `change_review.review_items` 写入任务包，每个任务附带该入口关联的变更文件列表。子代理分析入口时必须同时读取这些文件在基线与目标两侧的内容。

### 3. `collect` 校验变更核对记录

入口结果 schema（`biz-flow.entry-result`）新增可选字段 `change_review`：

```json
"change_review": [
  {"item_id": "CR-...", "disposition": "doc_updated" | "doc_unchanged" | "not_business_change", "evidence_ids": ["<source proof id>"], "note": "<中文说明>"}
]
```

门禁规则：

- 任务包中关联到该入口的每个 `review_item` 必须在结果中恰好出现一次；缺失即拒绝该入口结果。
- `disposition=doc_unchanged` 和 `not_business_change` 必须至少引用一条固定提交的来源证明，不能只用文字说明。
- `disposition` 为 `doc_updated` 时，对应模块文档的摘要必须相对已验收文档发生变化；否则拒绝。纯格式或行号变化不算变化，比较使用去除证据注释后的正文摘要。
- 模型对 `undetermined_files` 的判定写入 `unknowns` 或给出带证据的 `not_business_change`；存在未处理的 `undetermined_files` 时该入口按未决处理。

### 4. `up_to_date` 输出补充变更核对摘要

`discover` / `prepare` / `check` 的早退分支在 `up_to_date` 负载中追加：

```json
"change_review_summary": {
  "baseline_commit": "<SHA 或 null>",
  "baseline_kind": "previous_accepted" | "unavailable",
  "changed_file_count": 0,
  "reviewed_item_count": 0,
  "reviewed_run_id": "<run id>",
  "disposition_counts": {"doc_updated": 0, "doc_unchanged": 0, "not_business_change": 0},
  "review_path": "<共享状态目录下的 review 报告路径>"
}
```

摘要来自上一次已验收运行的 `change_review` 记录。没有记录（旧运行）时 `reviewed_item_count` 为 `null` 并标注 `legacy_run_without_review`，不得推断为“已核对”。

### 5. Skill 文档修改

| 文件 | 修改内容 |
| --- | --- |
| `skills/biz-flow-doc-generator/SKILL.md` | 第一步增加：`discover` 返回 `up_to_date` 时，必须读取并展示 `change_review_summary`；明确说明变更核对发生在哪一次验收运行中。第二步增加：分析入口前运行 `review-changes`，逐项核对 `review_items` 并在结果中提交 `change_review` |
| `references/analysis-policy.md` “增量与完成报告” | 增加“变更核对”小节：以变更文件为轴的要求、三种处置方式及证据要求、完成报告必须包含的核对表 |
| `references/verification.md` | 增加第 6.9.0 门禁：核对项缺失、处置无证据、`doc_updated` 但文档未变三种注入用例必须失败 |
| `references/requirements-matrix.md` | 增加“变更核对”需求行与验收标准 |
| `references/version-management.md` | 说明 `change_review` 随运行清单保存，旧运行缺少该字段时按 `legacy_run_without_review` 处理，不补写 |
| `agents/openai.yaml` | `default_prompt` 增加“`up_to_date` 时仍需展示变更核对摘要”的要求 |

完成报告必须直接展示核对表，不能只给链接或汇总：

| 变更文件 | 关联入口 | 文档模块 | 处置 | 依据 |
| --- | --- | --- | --- | --- |

### 6. 版本与兼容

- Skill 版本 `6.8.0 → 6.9.0`，领域 schema `9 → 10`，宿主协议 `5.0 → 5.1`，适配器版本不变。
- 旧运行缺少 `change_review`：读取入口按现有规则拒绝为“不受支持的运行”，与现有协议升级处理一致，不做迁移或补写。
- `review-changes` 为新增只读命令，不改变现有命令的退出码语义；`input_contract` 等六项门禁的判定逻辑不变，新增校验归入 `entry_reconciliation` 与 `business_copy`。

## 验证

### 自动化用例

| 编号 | 场景 | 期望 |
| --- | --- | --- |
| V1 | 无已验收基线 | `baseline_kind=unavailable`，`review_items` 为空，不推断 |
| V2 | 基线到目标无变化 | `changed_files` 为空，`review_items` 为空 |
| V3 | 仅修改入口可达文件 | 该文件 `relation=reachable`，关联入口与模块正确 |
| V4 | 仅修改测试文件 | `relation=non_business`，附源码证据 |
| V5 | 修改非可达的业务文件 | `relation=outside_reachable`，进入 `undetermined_files` |
| V6 | 仅修改文档后缀文件 | `doc_only=true`，不生成 `review_items` |
| V7 | 目标等于基线 | 回退到上一基线，`baseline_kind=previous_accepted` |
| V8 | 无更早基线 | `baseline_kind=unavailable`，退出码 0 |
| V9 | 任务包含核对项但结果缺失 | `collect` 拒绝该入口 |
| V10 | `doc_unchanged` 无来源证明 | `collect` 拒绝 |
| V11 | `doc_updated` 但文档正文摘要未变 | `check` 失败 |
| V12 | `undetermined_files` 未处理 | 入口按未决处理，`accept` 拒绝 |
| V13 | 旧运行无 `change_review` | `up_to_date` 返回 `legacy_run_without_review`，不推断 |
| V14 | `review-changes` 只读 | 运行前后项目文件、版本锁、运行清单字节一致 |

V1–V8、V13、V14 在 Git 夹具上覆盖 Java/Spring、Python/FastAPI、TypeScript/Nest 三种技术栈；V9–V12 通过 `inspect --validate-result`、`collect`、`check`、`verify`、`accept` 诊断定位到失败入口。

### 回归

- 运行时：`src/test/test_skill_contract.py` 及 biz-flow 相关测试全部通过。
- Skill 契约：`scripts/sync_sequence_conventions.py` 通过；`SKILL.md` 与 `agents/openai.yaml` 引用的参考文件全部存在。
- 完整验证：

```text
python -m pytest -q
python -m compileall -q src/toolkit src/test
python -m scripts/sync_sequence_conventions.py --check
git diff --check
```

- 真实项目验证：在 `mno-python-test` 测试仓上分别对 `mno_rcp`、`mno_traffic` 运行 `review-changes`，核对 mno-rcp（`0558622..618fbf5`，146 个文件）和 mno-traffic（`32d55c3..6eae652`，185 个文件）两个区间的变更文件分类是否合理，并抽查 `outside_reachable` 与 `non_business` 的判定。

## 交付顺序

1. `review-changes` 命令与 `comparison.change_review` 结构（V1–V8、V13、V14）。
2. `up_to_date` 补充 `change_review_summary`（V13）。
3. 任务包携带核对项、结果字段与 `collect` / `check` 门禁（V9–V12）。
4. Skill 文档、`openai.yaml`、需求矩阵与版本号同步。
5. `scripts/release.py` 重新生成 npm 载荷，完成隔离安装与 `doctor`。
6. 在 `mno-python-test` 上做真实项目验证。

每一步独立可验证；第 1、2 步先交付即可消除“`up_to_date` 时无变更核对依据”的汇报缺口，第 3 步之后才形成完整的可审计闭环。

## 实施记录与最终修订（6.9.0）

本节只记录最终实现相对原方案的必要修订，不重写前述设计：

1. **报告路径隔离。** `review-changes` 报告落盘为 `<标识>.changes.review.json`；有已验收运行时标识为该 run_id，否则为 target_commit 前 32 位。`prepare` 使用本次运行 ID 写 `<run_id>.review.json`，不得被只读报告覆盖。无已验收运行时的 target 派生标识不是运行 ID，`clean` 不保证清理该报告。
2. **prepare 使用目标侧事实。** 核对报告由本次目标的 `entry_facts` 与 mapping 生成；基线始终是当前已验收提交。目标等于基线时仍为 `baseline_kind=accepted` 且没有变化，不回退上一基线。无基线时是正常空核对项；git diff 失败或报告不可用时保留脱敏诊断、空核对项且不写报告。目标规则是报告不可用时不得最终 accept 或推进验收基线，实际执行以最终 CLI 门禁为准；最终 CLI 在 check 返回 `CHANGE_REVIEW_UNAVAILABLE`，verify 不推进且 accept 拒绝。当前协议任务包没有可选核对项字段时，`prepare --resume` 按无核对项处理。
3. **共享未决项共同处置。** `entry_ids` 为空的 undetermined 核对项不随单个任务分发；每个入口都必须给出带有效来源证明的 `not_business_change`，或在 `business_flow.unknowns` 中明确写出该文件。写入 unknowns 不免除既有的完整验收阻断。
4. **正文变化的严格定义。** `doc_updated` 要求关联的所有模块文档正文摘要都变化，不采用只更新一个模块的宽松规则。摘要去掉全部 HTML 注释，合并连续空白，去掉行首尾空白与空行后计算 SHA-256；prepare 冻结旧摘要，check/verify/accept 共用校验。
5. **非业务判定收严。** 只按测试目录段、`EXCLUDED_DIRS`、固定提交的 `.devflow-biz-flow.json exclude`、文档后缀以及工具资产判断。工具资产严格限于 `ARTIFACT_ROOTS['biz-flow']` 下的文件及 `VERSION_FILES['biz-flow']` 版本锁本身，不以 `biz-flow-` 文件名前缀免除核对。reachable 关系优先，其余没有明确证据的文件进入 undetermined。review-changes 的 diff 失败直接报错且不写报告，不当作无变化。
6. **up_to_date 不推断已核对。** 没有清单处置字段或报告损坏/不可读时为 `legacy_run_without_review`，没有核对结论的运行不显示 reviewed，包括存在首次无基线空报告的情况。报告目标与验收提交不一致时为 `review_target_mismatch`，此时路径为 null；完整匹配才显示 reviewed、计数、处置分布和 review_path。原 up_to_date 触发条件不变。
7. **协议升级不迁移。** 最终为 Skill 6.9.0、领域 schema 10、宿主协议 5.1、adapter 6.8.0、事实缓存版本 5；schema 常量中的 `protocol_version` 同步为 5.1。旧版本运行按既有严格协议规则重新 prepare，不迁移、不补字段；保存及读取 change_review 与 legacy 行为以此为准。
8. **核对不是复用。** 原方案排除的“跨包复用”仍未实现：`comparison.reuse=none` 时全部入口重新分析，`prepare --resume` 只复用同一任务包内的有效结果与回执。变更核对、`comparison.impact` 与“分层过滤后的增量复用”目标策略分别记录，不混写为运行时能力。

V1–V14 的验证场景分别由 `src/test/biz_flow_doc_generator/test_review_changes.py`、`test_review_gates.py` 和 `test_uptodate_review_summary.py` 覆盖；报告不可用的最终 accept 拒绝门禁也在 `test_review_gates.py` 中覆盖。这里只记录测试文件覆盖，不在没有实际执行证据时宣称全量测试通过。
