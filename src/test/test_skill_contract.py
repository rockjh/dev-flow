from __future__ import annotations

import re
import runpy
import tempfile
import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT / "skills"
SEQUENCE_RULES = runpy.run_path(str(ROOT / "scripts/sync_sequence_conventions.py"))
SNAPSHOT_POLICY = runpy.run_path(str(ROOT / "scripts/verify_git_snapshot_policy.py"))


class SkillContractTests(unittest.TestCase):
    def test_all_sequence_consumers_use_the_owners_current_local_contract(self) -> None:
        self.assertEqual([], SEQUENCE_RULES["sync_conventions"](SKILLS, check=True))
        for skill in SKILLS.iterdir():
            if not (skill / SEQUENCE_RULES["REFERENCE"]).is_file():
                continue
            prompt = yaml.safe_load((skill / "agents/openai.yaml").read_text(encoding="utf-8"))["interface"]["default_prompt"]
            self.assertIn(SEQUENCE_RULES["REFERENCE"], prompt, skill)

    def test_new_sequence_consumers_cannot_skip_routing_or_drift_from_owner(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            skills = Path(temporary)
            reference = SEQUENCE_RULES["REFERENCE"]
            script = SEQUENCE_RULES["SCRIPT"]
            owner = skills / SEQUENCE_RULES["OWNER"]
            consumer = skills / "future-diagram-skill"
            for skill in (owner, consumer):
                (skill / "references").mkdir(parents=True)
                (skill / "agents").mkdir()
                (skill / "SKILL.md").write_text(f"sequenceDiagram: read {reference} and {script}", encoding="utf-8")
                (skill / "agents/openai.yaml").write_text(f"default_prompt: read {reference} and {script}", encoding="utf-8")
            source = owner / reference
            source.write_bytes((SKILLS / SEQUENCE_RULES["OWNER"] / reference).read_bytes())
            inspector = owner / script
            inspector.parent.mkdir(parents=True)
            inspector.write_bytes((SKILLS / SEQUENCE_RULES["OWNER"] / script).read_bytes())
            route = consumer / "SKILL.md"
            route.write_text("Generate 时序图", encoding="utf-8")
            sync = SEQUENCE_RULES["sync_conventions"]
            self.assertTrue(sync(skills))
            self.assertFalse((consumer / reference).exists())
            self.assertFalse((consumer / script).exists())
            route.write_text(f"Read {reference} and {script}", encoding="utf-8")
            prompt = consumer / "agents/openai.yaml"
            prompt.write_text("default_prompt: Generate sequence diagrams", encoding="utf-8")
            self.assertTrue(sync(skills))
            prompt.write_text(f"default_prompt: Read {reference} and {script}", encoding="utf-8")
            self.assertEqual([], sync(skills))
            self.assertEqual([], sync(skills, check=True))
            frozen = (consumer / reference).read_bytes()
            source.write_bytes(source.read_bytes() + b"\nOwner contract update.\n")
            self.assertTrue(sync(skills, check=True))
            self.assertEqual(frozen, (consumer / reference).read_bytes())
            self.assertEqual([], sync(skills))
            self.assertEqual(SEQUENCE_RULES["GENERATED"] + source.read_bytes(), (consumer / reference).read_bytes())
            self.assertEqual(SEQUENCE_RULES["SCRIPT_GENERATED"] + inspector.read_bytes(), (consumer / script).read_bytes())
            route.write_text("Read the local workflow", encoding="utf-8")
            prompt.write_text("default_prompt: Read the local workflow", encoding="utf-8")
            self.assertTrue(sync(skills, check=True))

    def test_shared_sequence_conventions_define_boundary_lifelines_and_message_resources(self) -> None:
        owner = SKILLS / SEQUENCE_RULES["OWNER"]
        reference = SEQUENCE_RULES["REFERENCE"]
        conventions = (owner / reference).read_text(encoding="utf-8")
        lower = conventions.lower()
        normalized = " ".join(lower.split())

        # 资源级允许表、executor 角色允许与资源级生命线措辞不得回到共享规范。
        for obsolete in (
            "resource-level candidates",
            "resource-level lifeline examples",
            "| `executor` |",
            "| `executor` ",
        ):
            self.assertNotIn(obsolete, lower)
        self.assertNotRegex(lower, r"(?m)^\s*\|\s*`?(?:middleware|database|storage|executor)`?\s*\|")

        # 边界级规则：生命线是交互边界，一个边界一条生命线；内部资源、执行单元、
        # 代码构件都不是生命线。
        for marker in (
            "allowed lifeline categories",
            "one boundary is one lifeline",
            "never draw a resource inside a boundary as a lifeline",
            "thread pools, executors",
            "code-level constructs",
            "`executor` is not a lifeline role",
            "may not allow a resource-level lifeline",
            "record the unresolved fact and stop the affected delivery",
            "other code-level constructs",
            "may not allow a resource-level lifeline",
        ):
            self.assertIn(marker, normalized)

        # 消息资源规则：技术边界的消息 caption 自身必须给出具体资源、可读描述和动作。
        for marker in (
            "### resource identity on messages",
            "caption must identify",
            "concrete resource",
            "human-readable description",
            "and the action",
            "on that message itself",
            "do not invent a resource",
            "record the gap and stop",
        ):
            self.assertIn(marker, normalized)

        # 共享规范不得绑定自然语言、标点或固定措辞。
        for language_bound in ("chinese description", "中文", "（中文说明）", "table_name"):
            self.assertNotIn(language_bound, lower)

        # 消费者副本必须与 owner 一致（包括生成头）；比较前只归一化换行符。
        expected = (SEQUENCE_RULES["GENERATED"] + conventions.encode("utf-8")).replace(b"\r\n", b"\n")
        for consumer in ("biz-flow-doc-generator", "python-api-test-generator"):
            copy = SKILLS / consumer / reference
            self.assertEqual(expected, copy.read_bytes().replace(b"\r\n", b"\n"), copy)

        # 通用 Skill 的强约束与默认提示词必须路由同一份边界规则。
        skill_text = (owner / "SKILL.md").read_text(encoding="utf-8")
        prompt = yaml.safe_load((owner / "agents/openai.yaml").read_text(encoding="utf-8"))["interface"]["default_prompt"]
        for document in (skill_text, prompt):
            self.assertIn("one boundary is one lifeline", document)
            self.assertIn("human-readable description", document)
            self.assertIn("unresolved", document)
        self.assertIn("references/diagram-conventions.md", skill_text)
        self.assertIn("references/diagram-conventions.md", prompt)

    def test_biz_flow_keeps_stricter_boundary_rules_without_storage_or_executor_lifelines(self) -> None:
        skill = SKILLS / "biz-flow-doc-generator"
        text = (skill / "SKILL.md").read_text(encoding="utf-8")
        policy = (skill / "references/analysis-policy.md").read_text(encoding="utf-8")
        presentation = (skill / "references/presentation.md").read_text(encoding="utf-8")
        verification = (skill / "references/verification.md").read_text(encoding="utf-8")
        combined = "\n".join((text, policy, presentation, verification))

        # 旧的自相矛盾措辞不得回来：storage/executor 不能再被写成允许或可补齐的生命线。
        for obsolete in (
            "属于 `storage`、`middleware`、`external` 或 `executor` 的每条生命线",
            "middleware、storage、external 或 executor 生命线",
            "(`service`, `middleware`, `database`, `storage`, `external`)",
        ):
            self.assertNotIn(obsolete, combined)

        # 各文档指向共享规范并只保留领域增量；更严格的领域硬门禁与中文业务描述仍在。
        for document in (text, policy, presentation, verification):
            self.assertIn("diagram-conventions", document)
        self.assertIn("never lifelines here", text)
        self.assertIn("physical tables/views/collections and other\nstorage boundaries are never lifelines here", text)
        self.assertIn("Chinese business description", text)
        self.assertIn("中文业务描述", policy)
        self.assertIn("`storage`、`executor` 或代码构件不是生命线", presentation)
        self.assertIn("`storage`、`executor` 及其他执行单元、代码构件不是生命线", verification)

        prompt = yaml.safe_load((skill / "agents/openai.yaml").read_text(encoding="utf-8"))["interface"]["default_prompt"]
        self.assertIn("one boundary is one lifeline", prompt)
        self.assertIn("does not allow storage or executor lifelines", prompt)
        self.assertNotIn("executor cannot be a lifeline", prompt)

    def test_all_skill_diagram_examples_pass_the_runtime_gate(self) -> None:
        from toolkit.core.sequence import validate_sequence

        count = 0
        for path in SKILLS.rglob("*.md"):
            for diagram in re.findall(r"```mermaid\s*\n(.*?)```", path.read_text(encoding="utf-8"), re.DOTALL):
                if "sequenceDiagram" in diagram:
                    count += 1
                    self.assertEqual([], validate_sequence(diagram), path)
        self.assertGreater(count, 0)

    def test_every_installable_skill_has_a_domain_specific_prompt_contract(self) -> None:
        skill_files = sorted(SKILLS.glob("*/SKILL.md"))
        self.assertTrue(skill_files)

        for skill_file in skill_files:
            skill_dir = skill_file.parent
            relative = skill_dir.relative_to(SKILLS).as_posix()
            expected_name = relative
            frontmatter = self._frontmatter(skill_file)
            self.assertEqual(expected_name, frontmatter.get("name"), skill_file)
            self.assertTrue(frontmatter.get("description"), skill_file)

            agent_file = skill_dir / "agents" / "openai.yaml"
            self.assertTrue(agent_file.is_file(), agent_file)
            document = yaml.safe_load(agent_file.read_text(encoding="utf-8"))
            self.assertTrue(set(document) <= {"interface", "policy", "dependencies"}, agent_file)
            self.assertIn("interface", document, agent_file)
            interface = document["interface"]
            self.assertTrue(
                {"display_name", "short_description", "default_prompt"}.issubset(interface),
                agent_file,
            )
            prompt = interface["default_prompt"]
            self.assertNotIn("skill_version", interface, agent_file)
            self.assertNotIn("version_file", interface, agent_file)
            if expected_name == "python-api-test-generator":
                self.assertIn("已安装的 devflow CLI", prompt, agent_file)
                self.assertIn("权威脱敏路径", prompt, agent_file)
                self.assertIn("不安全或校验失败时停止", prompt, agent_file)
            else:
                self.assertIn("installed devflow CLI", prompt, agent_file)
                self.assertIn("redacted authoritative", prompt, agent_file)
                self.assertIn("stop when", prompt, agent_file)
            self.assertIn(expected_name, prompt, agent_file)
            for reference in re.findall(r"references/[\w./-]+\.md", skill_file.read_text(encoding="utf-8") + "\n" + prompt):
                target = (skill_dir / reference).resolve()
                self.assertTrue(target.is_relative_to(skill_dir.resolve()), reference)
                self.assertTrue(target.is_file(), target)

    def test_all_native_agent_prompts_allow_ten_child_parallel_budget(self) -> None:
        for name in (
            "biz-flow-doc-generator",
            "python-api-test-generator",
            "sequence-diagram-generator",
            "architecture-diagram-generator",
        ):
            prompt = yaml.safe_load(
                (SKILLS / name / "agents/openai.yaml").read_text(encoding="utf-8")
            )["interface"]["default_prompt"]
            self.assertIn("10", prompt, name)
            self.assertTrue(
                "main Agent is not counted" in prompt or "主 Agent 不计入" in prompt,
                name,
            )

    def test_only_canonical_skills_are_distributed(self) -> None:
        self.assertEqual(
            {"biz-flow-doc-generator", "python-api-test-generator", "sequence-diagram-generator", "architecture-diagram-generator"},
            {path.name for path in SKILLS.iterdir() if path.is_dir()},
        )

    def test_python_api_defaults_to_evidence_review_and_routes_owner_handoffs(self) -> None:
        skill = SKILLS / "python-api-test-generator"
        text = (skill / "SKILL.md").read_text(encoding="utf-8")
        prompt = yaml.safe_load((skill / "agents/openai.yaml").read_text(encoding="utf-8"))["interface"]["default_prompt"]
        for document in (text, prompt):
            for marker in (
                "devflow python-api", "调用方目标", "可观察结果", "主动查",
                "references/case-matrix.md", "references/parallel-generation.md", "references/native-scenario-owners.md",
                "references/offline-swagger.md", "Git 已提交快照门禁", "仅供过程使用的临时工件",
            ):
                self.assertIn(marker, document)
        body = text.split("# Python API 与端到端测试", 1)[1]
        self.assertLess(body.index("调用方目标"), body.index("devflow python-api"))
        for marker in (
            "协议缺少预期", "材料未套模板", "哪个断言", "禁止把现状观察写成业务规范", "禁止要求用户新增配置",
            "contract-draft", "full-matrix", "pending", "排除执行", "一业务包一份 Markdown",
        ):
            self.assertIn(marker, text)
        matrix = (skill / "references/case-matrix.md").read_text(encoding="utf-8")
        for marker in (
            "service/module → endpoint → branch/design_rule → case_id", "explicit / derived / unknown",
            "幂等", "并发", "review_required", "轮询", "恢复", "复核问题", "仅能证明当前实现", "选择能隔离目标条件的值",
        ):
            self.assertIn(marker, matrix)
        workers = (skill / "references/parallel-generation.md").read_text(encoding="utf-8")
        for marker in (
            "tasks_prepared", "partial", "attempt", "单槽位", "明确串行授权", "活动重叠", "文件摘要",
            "`reviews`", "`case_id`", "`endpoint_id`", "`resolved`", "`unresolved`", "`conflict`", "`characterization`",
            "`basis`", "`conclusion`", "`sources`", "`question`", "`effect`", "`conditions`", "禁止制造空壳文件",
            "`end_line`", "`sha256`", "`qa/openapi/<service>/openapi.json`", "主 Agent 复核",
        ):
            self.assertIn(marker, workers)

    def test_python_api_prompt_routes_fixed_upstream_acceptance_and_candidate_publication(self) -> None:
        skill = SKILLS / "python-api-test-generator"
        text = (skill / "SKILL.md").read_text(encoding="utf-8")
        prompt = yaml.safe_load((skill / "agents/openai.yaml").read_text(encoding="utf-8"))["interface"]["default_prompt"]
        for document in (text, prompt):
            for marker in ("references/version-management.md", "references/integration-policy.md", "references/incremental-generation.md"):
                self.assertIn(marker, document)
        for marker in ("version-check", "qa/conf/config.yaml", "固定 SHA", "biz-flow", "OpenAPI", "--prepare", "--revisit-pending",
                       "candidate_project", "publish-update"):
            self.assertIn(marker, text)
        self.assertLess(text.index("冻结可复用操作"), text.index("publish-update"))
        upstream = (skill / "references/integration-policy.md").read_text(encoding="utf-8")
        for marker in ("biz-flow-doc-generator", "docs/biz-flow/<service_id>/", "collect", "连续两次成功 `verify`", "`accept`", "本机全范围"):
            self.assertIn(marker, upstream)
        versions = (skill / "references/version-management.md").read_text(encoding="utf-8")
        for marker in ("--target service=fullSHA", "完整 SHA", "已提交映射", "映射摘要仅取规范化后的仓库字段"):
            self.assertIn(marker, versions)
        incremental = (skill / "references/incremental-generation.md").read_text(encoding="utf-8")
        for marker in (
            "--business-plan", "publish-update --project <独立测试项目> --candidate <candidate_id>", "正式项目锁", "候选封印", "未确认删除",
            "`up_to_date` 表示当前领域 schema 下版本和输入一致", "续做尚未查证", "`--revisit-pending` 重开", "查询、检查及执行不会发起续做",
        ):
            self.assertIn(marker, incremental)
        coverage = (skill / "references/coverage-manifest.md").read_text(encoding="utf-8")
        for marker in ("coverage_action", "review_pending", "await_evidence", "纯缺口包仍应有结论"):
            self.assertIn(marker, coverage)

    def test_python_api_workspace_documents_qa_openapi_source_and_binding(self) -> None:
        skill = SKILLS / "python-api-test-generator"
        policy = (skill / "references/offline-swagger.md").read_text(encoding="utf-8")
        versions = (skill / "references/version-management.md").read_text(encoding="utf-8")
        for marker in ("常规入口统一使用 `--project`", "JSON 文档内部 `$ref`", "完整离线协议只保留在已提交的 `qa/openapi/`",
                       "Agent 不得自动 `git commit`", "不同 Tag 合包"):
            self.assertIn(marker, policy)
        for marker in ('seal.bindings["service:<service>"].openapi', "`path`", "`qa_commit`", "`source_commit`", "`sha256`"):
            self.assertIn(marker, versions)
        for reference in ("references/offline-swagger.md", "example/README.md"):
            lines = (skill / reference).read_text(encoding="utf-8").splitlines()
            commands = [line for line in lines if line.startswith("devflow python-api generate --project <独立测试项目>")]
            self.assertTrue(commands, reference)
            for command in commands:
                self.assertNotIn("--openapi", command)

    def test_qa_artifact_and_execution_gates_are_routed_in_both_python_prompts(self) -> None:
        skill = SKILLS / "python-api-test-generator"
        text = (skill / "SKILL.md").read_text(encoding="utf-8")
        prompt = yaml.safe_load((skill / "agents/openai.yaml").read_text(encoding="utf-8"))["interface"]["default_prompt"]
        for document in (text, prompt):
            for marker in ("references/qa-artifact-policy.md", "references/custom-task-policy.md", "另行授权"):
                self.assertIn(marker, document)
        for marker in ("--suite custom", "--task", "常规 pytest", "用户本人", "确认执行<环境>环境", "受保护目标", "业务 I/O 为零"):
            self.assertIn(marker, text)
        artifacts = (skill / "references/qa-artifact-policy.md").read_text(encoding="utf-8")
        for marker in ("Mock 由项目配置", "不生成独立 Mock 或场景 YAML"):
            self.assertIn(marker, artifacts)
        config = (skill / "references/execution-config.md").read_text(encoding="utf-8")
        for marker in (
            "qa/conf/config.yaml", "qa/env/<env>.yaml", "--env", "PYTHON_API_AUTHORIZATION_REF", "首次业务调用前重新核对",
            "请求方法只作初筛线索", "实际调用服务", "精确协议路径模板", "主 Agent 复核", "无法证明影响时停止相关执行",
        ):
            self.assertIn(marker, config)
        for environment in ("test", "uat", "prod"):
            self.assertIn(f"确认执行{environment}环境", config)
        mock = (skill / "references/mock-controls.md").read_text(encoding="utf-8")
        for marker in ("DEVFLOW_MOCK_EVIDENCE_REF", "exclusive_mock_target", "test_support", "excluded", "严禁退回真实外部目标"):
            self.assertIn(marker, mock)
        execution = (skill / "references/execution-script-policy.md").read_text(encoding="utf-8")
        for marker in ("qa/execution/run_all.py", "qa/execution/<服务>/run_all.py", "--suite all", "跨服务场景在全量范围只选一次", "业务请求"):
            self.assertIn(marker, execution)

    def test_python_api_keeps_biz_flow_and_report_version_requirements(self) -> None:
        skill = SKILLS / "python-api-test-generator"
        policy = (skill / "references/integration-policy.md").read_text(encoding="utf-8")
        for marker in (
            "docs/biz-flow/<service_id>/", "accepted", "安装版", "旧版正式五项报告",
            "mermaid_layout=not_run", "`mermaid_render` 和 `mermaid_layout`",
        ):
            self.assertIn(marker, policy)

    def test_python_api_routes_standalone_e2e_mode(self) -> None:
        skill = SKILLS / "python-api-test-generator"
        text = (skill / "SKILL.md").read_text(encoding="utf-8")
        prompt = yaml.safe_load((skill / "agents/openai.yaml").read_text(encoding="utf-8"))["interface"]["default_prompt"]
        for document in (text, prompt):
            for marker in (
                "qa/e2e/", "qa/contracts/python-api-test-generator-version.json", "e2e-init", "e2e-discover",
                "e2e-generate", "e2e-check", "e2e-source-status", "e2e-run",
                "references/standalone-e2e/workflow.md", "--suite e2e",
            ):
                self.assertIn(marker, document)
        for reference in re.findall(r"references/standalone-e2e/[\w./-]+\.md", text):
            self.assertTrue((skill / reference).is_file(), reference)
        workflow = (skill / "references/standalone-e2e/workflow.md").read_text(encoding="utf-8")
        for marker in (
            "python-api.e2e.scenario", "python-api.e2e.host-task", "python-api.e2e.host-results",
            "python-api.e2e.serial-approval",
            "qa/e2e/analysis/", "qa/e2e/configuration/", "qa/e2e/docs/e2e/", "qa/e2e/artifacts/e2e-run.json",
            "workspace_inventory", "shared_integration", "tasks_prepared", "串行",
        ):
            self.assertIn(marker, workflow)
        execution_config = (skill / "references/standalone-e2e/execution-config.md").read_text(encoding="utf-8")
        for marker in (
            "PYTHON_API_E2E_ENABLE_DATABASE_CONTROL", "PYTHON_API_E2E_CONTROL_AUTHORIZATION_REF",
            "PYTHON_API_E2E_CONTROL_ENVIRONMENT", "PYTHON_API_E2E_ENABLE_MUTABLE_CONFIGURATION",
            "PYTHON_API_E2E_MUTABLE_CONFIGURATION_AUTHORIZATION_REF", "PYTHON_API_E2E_ENABLE_MESSAGE_PUBLISH",
            "PYTHON_API_E2E_MESSAGE_PUBLISH_AUTHORIZATION_REF", "PYTHON_API_E2E_ENABLE_DANGEROUS_CONTROL",
            "PYTHON_API_E2E_DANGEROUS_CONTROL_AUTHORIZATION_REF",
        ):
            self.assertIn(marker, execution_config)
        for old_marker in (r"(?<!PYTHON_API_)E2E_ENABLE_DATABASE_CONTROL", r"(?<!PYTHON_API_)E2E_CONTROL_AUTHORIZATION_REF"):
            self.assertNotRegex(execution_config, old_marker)
        policies = (skill / "references/standalone-e2e/integration-policy.md").read_text(encoding="utf-8")
        for marker in ("旧版正式五项报告", "mermaid_layout=not_run", "`mermaid_render`", "`mermaid_layout`",
                       "--biz-flow-project", "--biz-flow-service", "--design-root", "--design-file"):
            self.assertIn(marker, policies)
        for path in (skill / "references/standalone-e2e").glob("*.md"):
            body = path.read_text(encoding="utf-8")
            self.assertNotIn("本节规定端到端测试的业务流程", body, path)
            self.assertNotRegex(body, r"(?<!PYTHON_API_)E2E_[A-Z]+_", path)

    def test_python_api_example_accounts_for_all_task_cases(self) -> None:
        source = ROOT / "src/test/python_api_test_generator/example/task_management_input/cases.yaml"
        cases = yaml.safe_load(source.read_text(encoding="utf-8"))["cases"]
        reconciliation = SKILLS / "python-api-test-generator/example/task-management-reconciliation.md"
        current_ids = re.findall(r"^\| `([A-Z0-9_]+)` \|", reconciliation.read_text(encoding="utf-8"), re.MULTILINE)
        self.assertEqual(30, len(cases))
        self.assertEqual(4, len({case["endpoint_id"] for case in cases}))
        self.assertCountEqual([case["id"] for case in cases], current_ids)

    def test_release_git_gate_reports_missing_registered_skill_routes(self) -> None:
        name = "python-api-test-generator"
        missing = SNAPSHOT_POLICY["missing_policy_files"]
        self.assertEqual([], missing(SKILLS, [name]))
        with tempfile.TemporaryDirectory() as temporary:
            skills = Path(temporary)
            self.assertEqual([f"{name}/SKILL.md", f"{name}/agents/openai.yaml"], missing(skills, [name]))
            skill = skills / name / "SKILL.md"
            skill.parent.mkdir()
            skill.write_text("Git 已提交快照门禁", encoding="utf-8")
            self.assertIn(f"{name}/SKILL.md", missing(skills, [name]))
            skill.write_text("Git 已提交快照门禁，成功后清理仅供过程使用的临时工件", encoding="utf-8")
            self.assertEqual([f"{name}/agents/openai.yaml"], missing(skills, [name]))

    def test_version_file_contract_is_explicit_per_domain(self) -> None:
        expected = {
            "biz-flow-doc-generator": "docs/biz-flow/biz-flow-doc-generator-version.json",
            "python-api-test-generator": "qa/contracts/python-api-test-generator-version.json",
            "sequence-diagram-generator": "docs/sequence-diagram/sequence-diagram-generator-version.json",
            "architecture-diagram-generator": "docs/architecture-diagram/architecture-diagram-generator-version.json",
        }
        for name, path in expected.items():
            text = (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")
            prompt = yaml.safe_load((SKILLS / name / "agents" / "openai.yaml").read_text(encoding="utf-8"))["interface"]["default_prompt"]
            self.assertIn(path, text)
            self.assertIn("skill_version", text)
            self.assertIn(path, prompt)

    def test_biz_flow_prompt_and_skill_cover_revised_workflow(self) -> None:
        skill = SKILLS / "biz-flow-doc-generator"
        text = (skill / "SKILL.md").read_text(encoding="utf-8")
        prompt = yaml.safe_load((skill / "agents" / "openai.yaml").read_text(encoding="utf-8"))["interface"]["default_prompt"]
        policy = (skill / "references/analysis-policy.md").read_text(encoding="utf-8")
        behavior = (skill / "references/behavior-evidence.md").read_text(encoding="utf-8")
        for required in ("whole project", "language- and framework-agnostic", "read-only entry",
                         "sequenceDiagram", "autonumber"):
            self.assertIn(required, text)
        # 分析契约与语言无关：不得把某个平台/框架的接收器或项目包名写成规则。
        self.assertNotIn("doExecute", text)
        self.assertNotIn("doServe", text)
        self.assertNotIn("com.seres", text)
        for value in (text, prompt):
            self.assertNotIn("core_capabilities", value)
            self.assertIn("references/behavior-evidence.md", value)
            self.assertIn("check --stage entries --commit", value)
            self.assertIn("verification report", value)
            self.assertIn("discover --refresh", value)
            self.assertIn("mermaid_layout", value)
            self.assertIn("qa/conf/config.yaml", value)
        self.assertIn("evidence_request", behavior)
        self.assertIn("fixed order", text)
        self.assertIn("module-confirmed", text)
        self.assertIn("references/requirements-matrix.md", text)
        for required in ("@Tag.description", "@Operation.summary/description", "允许使用分号", "HTML"):
            self.assertIn(required, policy)

    def test_biz_flow_traces_beyond_static_leads_and_missing_persistence(self) -> None:
        skill = SKILLS / "biz-flow-doc-generator"
        text = (skill / "SKILL.md").read_text(encoding="utf-8")
        prompt = yaml.safe_load((skill / "agents/openai.yaml").read_text(encoding="utf-8"))["interface"]["default_prompt"]
        policy = (skill / "references/analysis-policy.md").read_text(encoding="utf-8")
        behavior = (skill / "references/behavior-evidence.md").read_text(encoding="utf-8")
        presentation = (skill / "references/presentation.md").read_text(encoding="utf-8")
        matrix = (skill / "references/requirements-matrix.md").read_text(encoding="utf-8")
        orchestration = (skill / "references/agent-orchestration.md").read_text(encoding="utf-8")
        for required in ("Treat frozen calls, participants", "Empty or unresolved persistence facts are not proof"):
            self.assertIn(required, text)
        self.assertIn("Treat frozen facts as leads", prompt)
        self.assertIn("missing or unknown persistence facts do not prove absence", prompt)
        self.assertIn("`persistence_actions` 为空或 `coverage.persistence=unknown` 都不构成“无持久化”的证明", policy)
        self.assertIn("属于当前运行边界的实现仍压缩在服务内，它真正使用的数据库、消息或外部服务保留独立边界", behavior)
        self.assertIn("真实外部边界也不因组件已装配到当前服务而消失", presentation)
        self.assertIn("缺数据库生命线须是已分析实际行为无此交互，而不是冻结事实未提供", matrix)
        self.assertIn("不预设某类项目或实现的答案", orchestration)
        # 规则解释如何继续取证与保留缺口，不绑定具体组织、项目或技术栈的案例。
        combined = "\n".join((text, prompt, policy, behavior, presentation, matrix, orchestration))
        for project_specific in ("mno-operator", "mno_rcp", "OperatorApn", "1.0.7", "com.seres"):
            self.assertNotIn(project_specific, combined)

    def test_biz_flow_workspace_examples_bind_service_and_verification_run(self) -> None:
        skill = SKILLS / "biz-flow-doc-generator"
        for reference in (skill / "references/verification.md", skill / "example/README.md"):
            lines = reference.read_text(encoding="utf-8").splitlines()
            commands = [line for line in lines if line.startswith("devflow biz-flow ")]
            for command in commands:
                with self.subTest(command=command):
                    self.assertIn("--project <测试仓根> --service <服务ID>", command)
                    if re.search(r"\bbiz-flow (?:verify|accept)\b", command):
                        self.assertIn("--run-id <run-id>", command)
            self.assertEqual(2, sum(line.startswith("devflow biz-flow verify ") for line in commands))

    def test_biz_flow_business_project_mode_uses_docs_biz_flow_without_service_subdirectory(self) -> None:
        skill = SKILLS / "biz-flow-doc-generator"
        text = (skill / "SKILL.md").read_text(encoding="utf-8")
        prompt = yaml.safe_load((skill / "agents" / "openai.yaml").read_text(encoding="utf-8"))["interface"]["default_prompt"]
        versions = (skill / "references" / "version-management.md").read_text(encoding="utf-8")
        verification = (skill / "references" / "verification.md").read_text(encoding="utf-8")
        for document in (text, prompt):
            self.assertIn("--project <业务项目根>", document)
            self.assertIn("docs/biz-flow/", document)
            # 业务项目模式不传 --service，且 QA 工作区的服务级文档根仍然保留。
            self.assertIn("--service", document)
            self.assertIn("docs/biz-flow/<service_id>/", document)
        self.assertIn("omit `--service`", text)
        self.assertIn("omit --service", prompt)
        self.assertIn("service-name subdirectory", text)
        self.assertIn("service-name subdirectory", prompt)
        for document in (versions, verification):
            self.assertIn("不传 `--service`", document)
        self.assertIn("docs/biz-flow/<service_id>/", versions)
    @staticmethod
    def _frontmatter(path: Path) -> dict[str, str]:
        lines = path.read_text(encoding="utf-8").splitlines()
        if not lines or lines[0].strip() != "---":
            raise AssertionError(f"missing frontmatter: {path}")
        try:
            end = lines.index("---", 1)
        except ValueError as exc:
            raise AssertionError(f"unterminated frontmatter: {path}") from exc
        value = yaml.safe_load("\n".join(lines[1:end]))
        if not isinstance(value, dict):
            raise AssertionError(f"invalid frontmatter: {path}")
        return value


if __name__ == "__main__":
    unittest.main()
