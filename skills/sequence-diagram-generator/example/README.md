# 时序图生成示例（revision-zero 基线）

本目录只保存 `sequence-diagram-generator` 示例项目的版本/所有权基线：

- `docs/sequence-diagram/sequence-diagram-generator-version.json`：本领域唯一的 revision-zero 基线，`revision` 为 0，没有任何运行、验收或发布记录。

示例源码与需求输入不在 Skill 安装载荷中，位于仓库测试侧：

```text
src/test/sequence_diagram_generator/example/amount_decision/
├── app.py          # 最小金额判定示例源码（只做静态读取，不执行）
├── requirements.md # 需求提案输入（金额判定规则 + 待实现的验收通知）
└── README.md       # 测试侧说明
```

使用已安装的 `devflow` 复核独立项目。子代理只在冻结的提交内读取源码。暂存和工作区改动只作诊断。若需为关联 QA 项目取材，先核对安装版能否绑定该服务的固定提交。

```powershell
# 1. 建立独立工作区，只复制测试侧示例输入并提交为 Git 快照
New-Item -ItemType Directory -Force C:\work\amount-decision | Out-Null
Copy-Item src\test\sequence_diagram_generator\example\amount_decision\app.py C:\work\amount-decision\
Copy-Item src\test\sequence_diagram_generator\example\amount_decision\requirements.md C:\work\amount-decision\
git -C C:\work\amount-decision init
git -C C:\work\amount-decision add app.py requirements.md
git -C C:\work\amount-decision commit -m "example: amount decision"

# 2. 按实现意图声明入口
devflow sequence-diagram-generator init --project C:\work\amount-decision
devflow sequence-diagram-generator discover --project C:\work\amount-decision --intent implementation --entry request
devflow sequence-diagram-generator prepare --project C:\work\amount-decision --run-id <run-id> --entry request --confirm

# 3. 或按需求提案声明输入片段
devflow sequence-diagram-generator discover --project C:\work\amount-decision --intent proposal --requirement-file C:\work\amount-decision\requirements.md
devflow sequence-diagram-generator prepare --project C:\work\amount-decision --run-id <run-id> --all-segments --confirm
```

示例输入没有宿主回执、子代理结果、`verify`/`accept` 记录和线上发布记录，**不是验收证据**，也不能复制回真实项目的 `docs/sequence-diagram/`。本目录的基线只用于说明版本文件形状与归属，不随练习工作区自动更新。
