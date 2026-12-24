"""Program enforced documentation gate for E2E scenarios."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from ...core.schema import E2E_DOCUMENT_BASELINE_SCHEMA, E2E_DOCUMENT_STATE_SCHEMA, SCENARIO_DOCUMENT_SCHEMA, validate_schema
from ...core.errors import DevflowError, ExitCode
from . import biz_flow
from . import lock as e2e_lock
from . import paths


STATE_NAME = paths.DOCUMENT_STATE
REQUIRED_SECTIONS = (
    "场景名称", "测试目标", "业务入口", "前置条件", "测试数据", "关键步骤",
    "预期结果", "异常和补偿", "biz-flow 引用", "Mermaid 时序图",
)
REQUIRED_EN_SECTIONS = (
    "scenario name", "test objective", "business entry", "preconditions",
    "test data", "key steps", "expected results", "exceptions and compensation",
    "biz-flow references", "mermaid sequence diagram",
)
_SHA = re.compile(r"^[0-9a-fA-F]{40}$")
_SECRET = re.compile(r"(?i)(?:password|passwd|secret|api[_ -]?key|access[_ -]?token|bearer)\s*[:=]\s*[^<>{}\s]+")
_ENV_VALUE = re.compile(r"(?:\$\{?[A-Z][A-Z0-9_]*\}?|\b(?:DATABASE_URL|REDIS_URL|AWS_[A-Z0-9_]+|[A-Z][A-Z0-9_]*(?:PASSWORD|TOKEN|SECRET|API_KEY))\s*=\s*[^\s`<>{}]+)")
_SCENARIO_HEADING = re.compile(r"^#{1,3}\s+(?:Scenario\s*:\s*|场景\s*[:：]\s*)?(.+?)\s*$", re.I)

# Keep the required headings in source form that is stable across console encodings.
REQUIRED_SECTIONS = tuple(bytes(value, "ascii").decode("unicode_escape") for value in (
    r"\u573a\u666f\u540d\u79f0", r"\u6d4b\u8bd5\u76ee\u6807", r"\u4e1a\u52a1\u5165\u53e3", r"\u524d\u7f6e\u6761\u4ef6", r"\u6d4b\u8bd5\u6570\u636e", r"\u5173\u952e\u6b65\u9aa4",
    r"\u9884\u671f\u7ed3\u679c", r"\u5f02\u5e38\u548c\u8865\u507f", r"biz-flow \u5f15\u7528", r"Mermaid \u65f6\u5e8f\u56fe",
))
_SCENARIO_HEADING = re.compile(r"^#{1,3}\s+(?:Scenario\s*:\s*|\u573a\u666f\s*[:\uff1a]\s*)?(.+?)\s*$", re.I)


class _UniqueLoader(yaml.SafeLoader):
    pass


def _construct_unique_mapping(loader: yaml.SafeLoader, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise yaml.YAMLError(f"duplicate key: {key}")
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_unique_mapping)


@dataclass(slots=True)
class DocumentIssue:
    code: str
    reason: str
    file: str = ""
    scenario: str = ""
    line: int | None = None
    allow_continue: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "file": self.file, "scenario": self.scenario, "line": self.line, "reason": self.reason, "allow_continue": self.allow_continue}

    def __str__(self) -> str:
        location = self.file or paths.DOCS_PREFIX.rstrip("/")
        if self.line:
            location += f":{self.line}"
        scope = f" scenario={self.scenario}" if self.scenario else ""
        return f"{self.code}: {self.reason} file={location}{scope} continue={str(self.allow_continue).lower()}"


@dataclass(slots=True)
class GateReport:
    recorded_commit: str | None = None
    current_commit: str | None = None
    clean: bool = True
    state: str = "missing"
    added: list[str] = field(default_factory=list)
    modified: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    no_document_impact: list[str] = field(default_factory=list)
    scenarios: list[dict[str, Any]] = field(default_factory=list)
    affected_scenarios: list[str] = field(default_factory=list)
    dirty_source_paths: list[str] = field(default_factory=list)
    impact_analysis: list[dict[str, Any]] = field(default_factory=list)
    issues: list[DocumentIssue] = field(default_factory=list)
    baseline_pending: bool = False

    @property
    def allowed(self) -> bool:
        return not self.issues

    def as_dict(self) -> dict[str, Any]:
        return {
            "recorded_commit": self.recorded_commit,
            "current_commit": self.current_commit,
            "clean": self.clean,
            "state": self.state,
            "added_requirements": self.added,
            "modified_requirements": self.modified,
            "deleted_requirements": self.deleted,
            "no_document_impact": self.no_document_impact,
            "scenarios": self.scenarios,
            "affected_scenarios": self.affected_scenarios,
            "dirty_source": self.dirty_source_paths,
            "impact_analysis": self.impact_analysis,
            "diagram_checks": [
                {"scenario": item["id"], "status": "failed" if any(issue.scenario == item["name"] and issue.code.startswith("DOCUMENT_DIAGRAM_") for issue in self.issues) else "passed"}
                for item in self.scenarios
            ],
            "unresolved": [issue.as_dict() for issue in self.issues],
            "allow_continue": self.allowed,
            "baseline_pending": self.baseline_pending,
        }


def _git(project: Path, *args: str) -> tuple[str | None, str | None]:
    from ...core.qa_workspace import git_executable

    try:
        result = subprocess.run([git_executable(), *args], cwd=project, capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        return None, str(exc)
    return result.stdout.strip(), None


def _state_path(project: Path) -> Path:
    return paths.document_state_path(project)


def _save_state(project: Path, state: dict[str, Any]) -> None:
    path = _state_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _load_state(project: Path) -> dict[str, Any]:
    try:
        value = json.loads(_state_path(project).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return {}
    return value if isinstance(value, dict) else {}


def select_biz_flow(project: Path, linked_project: Path | None, service: str | None, *, explicit_design=False) -> biz_flow.Link | None:
    if (linked_project is None) != (service is None):
        raise DevflowError("INVALID_ARGUMENT", "--biz-flow-project 和 --biz-flow-service 必须一起提供", ExitCode.ARGUMENT)
    expected = _load_state(project).get("biz_flow")
    if expected is None and linked_project is None:
        section = e2e_lock.read_section(project)
        expected = section.get("biz_flow")
    if explicit_design and (linked_project is not None or expected is not None):
        raise DevflowError("INVALID_ARGUMENT", "biz-flow 关联不能与 --design-root 或 --design-file 一起使用", ExitCode.ARGUMENT)
    if linked_project is not None:
        return biz_flow.read(linked_project, service)
    return biz_flow.recheck(expected) if expected is not None else None


def _state_issues(project: Path, state: dict[str, Any]) -> list[DocumentIssue]:
    if not state:
        return []
    required = {"status", "requirements", "requirement_sources", "candidates", "candidate_fingerprint", "input_fingerprint", "source_fingerprint"}
    schema_errors = validate_schema(E2E_DOCUMENT_STATE_SCHEMA, state)
    if schema_errors or set(state) - required - {"confirmed_at", "confirmation_summary", "rejected_at", "rejection_summary", "pending_changes", "biz_flow"} or not required.issubset(state):
        return [_issue("DOCUMENT_SYNC_BLOCKED", "document state has an invalid shape", _state_path(project))]
    sources = state.get("requirement_sources", [])
    if len(sources) != len(state.get("requirements", [])) or any(item.get("type") not in {"user", "design", "biz-flow"} for item in sources if isinstance(item, dict)):
        return [_issue("DOCUMENT_SYNC_BLOCKED", "every requirement must have an authorized source", _state_path(project))]
    if state.get("status") not in {"draft", "awaiting_confirmation", "confirmed", "generated"}:
        return [_issue("DOCUMENT_SYNC_BLOCKED", "document state has an invalid status", _state_path(project))]
    return []


def _fingerprint(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _reference_error(project: Path, ref: Any, linked: biz_flow.Link | None) -> str | None:
    if not isinstance(ref, dict) or not ref.get("file") or not ref.get("section"):
        return "biz-flow reference needs file and section"
    ref_file = str(ref["file"]).replace("\\", "/")
    if not ref_file.startswith("docs/biz-flow/"):
        return "biz-flow references must be under docs/biz-flow"
    try:
        if linked is None:
            text = (project / ref_file).read_text(encoding="utf-8")
        else:
            binding, materials = linked
            root = Path(binding["project"])
            raw = next((body for path, body in materials.items() if path.relative_to(root).as_posix() == ref_file), None)
            if raw is None:
                return "引用不在所选服务的已验收 biz-flow 文档内"
            text = raw.decode("utf-8")
    except (OSError, UnicodeError) as exc:
        return f"cannot read referenced biz-flow file: {exc}"
    section = str(ref["section"]).strip()
    if not section or not re.search(rf"^\s{{0,3}}#{{1,6}}\s+{re.escape(section)}\s*#?\s*$", text, re.I | re.M):
        return "referenced biz-flow section does not exist as a Markdown heading"
    return None


def _candidate_refs_valid(project: Path, candidates: list[dict[str, Any]], linked: biz_flow.Link | None) -> bool:
    for candidate in candidates:
        refs = candidate.get("biz_flow_refs") if isinstance(candidate, dict) else None
        if not isinstance(refs, list) or not refs or any(_reference_error(project, ref, linked) for ref in refs):
            return False
    return True


def _issue(code: str, reason: str, path: Path | str = "", scenario: str = "", line: int | None = None) -> DocumentIssue:
    return DocumentIssue(code, reason, str(path), scenario, line)


def validate_baseline(project: Path) -> tuple[str | None, list[DocumentIssue]]:
    path = e2e_lock.lock_path(project)
    if not path.is_file():
        return None, [_issue("DOCUMENT_BASELINE_MISSING", f"{paths.VERSION_LOCK} does not exist", path)]
    try:
        value = e2e_lock.require_document(project)
    except DevflowError as exc:
        return None, [_issue("DOCUMENT_BASELINE_INVALID", str(exc), path)]
    section = value.get("e2e")
    if not isinstance(section, dict):
        return None, [_issue("DOCUMENT_BASELINE_MISSING", f"{paths.VERSION_LOCK} has no e2e section", path)]
    baseline = section.get("document_baseline")
    commit = baseline.get("git_commit") if isinstance(baseline, dict) else None
    if commit is None:
        return None, [_issue("DOCUMENT_BASELINE_MISSING", "document_baseline.git_commit has not been recorded", path)]
    if not isinstance(commit, str) or not _SHA.fullmatch(commit):
        return None, [_issue("DOCUMENT_BASELINE_INVALID", "git_commit must be a complete 40 character SHA", path)]
    _, error = _git(project, "cat-file", "-e", f"{commit}^{{commit}}")
    if error:
        return None, [_issue("DOCUMENT_BASELINE_COMMIT_MISSING", f"recorded commit is not in this repository: {commit}", path)]
    head, error = _git(project, "rev-parse", "HEAD")
    if error or not head:
        return None, [_issue("DOCUMENT_BASELINE_INVALID", f"cannot compare recorded commit: {error or 'HEAD missing'}", path)]
    return commit, []


def _heading_key(value: str) -> str:
    return re.sub(r"[`*_：:]", "", value).strip().casefold()


def _parse_mermaid(text: str, path: Path, scenario: str, start_line: int) -> list[DocumentIssue]:
    from ...core.sequence import validate_sequence
    issues: list[DocumentIssue] = []
    blocks = re.findall(r"```mermaid\s*\n(.*?)```", text, flags=re.I | re.S)
    if len(blocks) != 1:
        return [_issue("DOCUMENT_DIAGRAM_MISSING", "each scenario must contain exactly one Mermaid diagram", path, scenario, start_line)]
    lines = [line.strip() for line in blocks[0].splitlines() if line.strip()]
    issues.extend(_issue("DOCUMENT_DIAGRAM_INVALID", error, path, scenario, start_line) for error in validate_sequence(blocks[0]))
    if not lines or lines[0].casefold() != "sequencediagram":
        issues.append(_issue("DOCUMENT_DIAGRAM_INVALID", "diagram must start with sequenceDiagram", path, scenario, start_line))
        return issues
    if not any(line.casefold() == "autonumber" for line in lines):
        issues.append(_issue("DOCUMENT_DIAGRAM_INVALID", "sequence diagram must contain autonumber", path, scenario, start_line))
    stack: list[str] = []
    branch_labels: list[str] = []
    results: list[str] = []
    has_request = False
    has_response = False
    alt_counts: list[list[int]] = []
    for offset, line in enumerate(lines, start_line):
        lower = line.casefold()
        if re.match(r"^(participant|actor)\s+", lower):
            continue
        if re.search(r"\w+\s*-+>>\s*\w+\s*:", line):
            has_request = True
        if re.search(r"\w+\s*-->>\s*\w+\s*:", line):
            has_response = True
        if lower.startswith(("alt ", "loop ", "opt ")):
            stack.append(lower.split()[0])
            alt_counts.append([0] if lower.startswith("alt ") else [])
            if lower.startswith("alt "):
                branch_labels.append(line)
        elif lower.startswith("else"):
            if not stack or stack[-1] != "alt":
                issues.append(_issue("DOCUMENT_DIAGRAM_BRANCH_INVALID", "else must be inside alt", path, scenario, offset))
            elif alt_counts and alt_counts[-1]:
                alt_counts[-1].append(0)
            branch_labels.append(line)
        elif lower == "end":
            if not stack:
                issues.append(_issue("DOCUMENT_DIAGRAM_INVALID", "unexpected end", path, scenario, offset))
            else:
                if stack[-1] == "alt" and alt_counts and alt_counts[-1] and not all(alt_counts[-1]):
                    issues.append(_issue("DOCUMENT_DIAGRAM_BRANCH_INVALID", "each alt branch needs a separate result", path, scenario, offset))
                stack.pop()
                if alt_counts:
                    alt_counts.pop()
        if any(token in lower for token in ("协议成功", "协议失败", "protocol success", "protocol failure")):
            results.append(line)
            if alt_counts and alt_counts[-1]:
                alt_counts[-1][-1] += 1
    if stack:
        issues.append(_issue("DOCUMENT_DIAGRAM_INVALID", "unclosed Mermaid block", path, scenario, start_line))
    if not has_request or not has_response:
        issues.append(_issue("DOCUMENT_DIAGRAM_INVALID", "diagram needs request and response messages", path, scenario, start_line))
    if any(line.casefold().startswith(("alt ", "else")) for line in lines):
        if not any(re.search(r"分支\s*[1-9]|branch\s*[1-9]", line, re.I) for line in branch_labels):
            issues.append(_issue("DOCUMENT_DIAGRAM_BRANCH_INVALID", "alt branches need labels such as 分支1/分支2", path, scenario, start_line))
        if any(line.casefold() == "par" or line.casefold().startswith("par ") for line in lines):
            issues.append(_issue("DOCUMENT_DIAGRAM_BRANCH_INVALID", "mutually exclusive paths cannot use par", path, scenario, start_line))
    lower_text = " ".join(lines).casefold()
    if re.search(r"逐条|每条|阈值|明细|逐项|each item|per item", lower_text) and not any(x.startswith("loop ") for x in (line.casefold() for line in lines)):
        issues.append(_issue("DOCUMENT_DIAGRAM_INVALID", "item processing must use loop/end", path, scenario, start_line))
    if re.search(r"异常|容错|中断|exception|timeout", lower_text) and not any(x.startswith("opt ") for x in (line.casefold() for line in lines)):
        issues.append(_issue("DOCUMENT_DIAGRAM_INVALID", "non-blocking exceptions must use opt/end", path, scenario, start_line))
    if not results:
        issues.append(_issue("DOCUMENT_DIAGRAM_RESULT_INCOMPLETE", "key results need protocol success or protocol failure", path, scenario, start_line))
    elif any(
        not re.search(r"落库|未落库|persist|stored|database", line, re.I)
        or not re.search(r"投递|未投递|不发送|不生成|消息|通知|任务|deliver|message|notify|none", line, re.I)
        for line in results
    ):
        issues.append(_issue("DOCUMENT_DIAGRAM_RESULT_INCOMPLETE", "each protocol result needs persistence and delivery semantics", path, scenario, start_line))
    if re.search(r"降级|快照为空|未达到阈值|观察结果缺失|不发送消息|不生成订单|degrad|empty snapshot|below threshold", " ".join(lines), re.I) and not any(line.casefold().startswith("note") for line in lines):
        issues.append(_issue("DOCUMENT_DIAGRAM_INVALID", "degradation and non-interrupting observations must use Note", path, scenario, start_line))
    # Validate Chinese documents using the actual semantic terms as well.
    zh_results = [line for line in lines if any(term in line for term in ("\u534f\u8bae\u6210\u529f", "\u534f\u8bae\u5931\u8d25"))]
    if zh_results:
        issues = [item for item in issues if item.code != "DOCUMENT_DIAGRAM_RESULT_INCOMPLETE"]
        if any(not re.search(r"\u843d\u5e93|\u672a\u843d\u5e93|\u6301\u4e45\u5316|persist|stored|database", line, re.I)
               or not re.search(r"\u6295\u9012|\u672a\u6295\u9012|\u4e0d\u53d1\u9001|\u4e0d\u751f\u6210|\u6d88\u606f|\u901a\u77e5|\u4efb\u52a1|deliver|message|notify|none", line, re.I)
               for line in zh_results):
            issues.append(_issue("DOCUMENT_DIAGRAM_RESULT_INCOMPLETE", "each protocol result needs persistence and delivery semantics", path, scenario, start_line))
    if any(line.casefold().startswith(("alt ", "else")) for line in lines) and any(re.search(r"\u5206\u652f\s*[1-9]|branch\s*[1-9]", line, re.I) for line in lines):
        issues = [item for item in issues if not (item.code == "DOCUMENT_DIAGRAM_BRANCH_INVALID" and "labels" in item.reason)]
        if branch_labels and not all(re.search(r"\u5206\u652f\s*[1-9]|branch\s*[1-9]", line, re.I) for line in branch_labels):
            issues.append(_issue("DOCUMENT_DIAGRAM_BRANCH_INVALID", "every alt/else branch needs an explicit branch label", path, scenario, start_line))
    if any(line.casefold().startswith("loop ") for line in lines):
        issues = [item for item in issues if not (item.code == "DOCUMENT_DIAGRAM_INVALID" and "item processing" in item.reason)]
    if any(line.casefold().startswith("opt ") for line in lines):
        issues = [item for item in issues if not (item.code == "DOCUMENT_DIAGRAM_INVALID" and "non-blocking exceptions" in item.reason)]
    if re.search(r"\u964d\u7ea7|\u5feb\u7167\u4e3a\u7a7a|\u672a\u8fbe\u5230\u9608\u503c|\u89c2\u5bdf\u7ed3\u679c\u7f3a\u5931|\u4e0d\u53d1\u9001\u6d88\u606f|\u4e0d\u751f\u6210\u8ba2\u5355", " ".join(lines), re.I) and any(line.casefold().startswith("note") for line in lines):
        issues = [item for item in issues if not (item.code == "DOCUMENT_DIAGRAM_INVALID" and "Note" in item.reason)]
    return issues


def validate_markdown(project: Path, *, linked: biz_flow.Link | None = None) -> tuple[list[dict[str, Any]], list[DocumentIssue]]:
    root = paths.docs_root(project)
    issues: list[DocumentIssue] = []
    scenarios: list[dict[str, Any]] = []
    if not root.is_dir():
        return [], [_issue("DOCUMENT_BASELINE_MISSING", f"{paths.DOCS_PREFIX.rstrip('/')} directory does not exist", root)]
    for path in sorted(root.glob("*.md")):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            issues.append(_issue("DOCUMENT_SYNC_BLOCKED", str(exc), path))
            continue
        if _SECRET.search(text) or _ENV_VALUE.search(text):
            issues.append(_issue("DOCUMENT_SYNC_BLOCKED", "document contains a credential-like value", path))
        section_names = {item.casefold() for item in (*REQUIRED_SECTIONS, *REQUIRED_EN_SECTIONS)}
        headings = [
            (index + 1, match.group(1).strip())
            for index, line in enumerate(text.splitlines())
            if (match := _SCENARIO_HEADING.match(line)) and _heading_key(match.group(1)) not in section_names
        ]
        if not headings:
            issues.append(_issue("DOCUMENT_SCENARIO_UNASSIGNED", "Markdown must contain at least one scenario heading", path))
            continue
        for index, (line_no, title) in enumerate(headings):
            end = headings[index + 1][0] - 1 if index + 1 < len(headings) else len(text.splitlines())
            block = "\n".join(text.splitlines()[line_no - 1:end])
            if re.search(r"```(?:python|pytest|javascript|typescript)\b", block, re.I):
                issues.append(_issue("DOCUMENT_SYNC_BLOCKED", "scenario Markdown must not contain copied test code", path, title, line_no))
            metadata_match = re.search(r"```ya?ml\s*\n(.*?)```", block, flags=re.I | re.S)
            metadata: dict[str, Any] = {}
            if metadata_match:
                try:
                    parsed = yaml.load(metadata_match.group(1), Loader=_UniqueLoader)
                    metadata = parsed if isinstance(parsed, dict) else {}
                except yaml.YAMLError:
                    issues.append(_issue("DOCUMENT_SCENARIO_UNASSIGNED", "scenario metadata is invalid YAML", path, title, line_no))
            scenario_id = str(metadata.get("id") or metadata.get("scenario_id") or "").strip()
            metadata_name = str(metadata.get("name") or "").strip()
            metadata_document = str(metadata.get("document") or "").strip()
            owner = str(metadata.get("owner") or metadata.get("module") or "").strip()
            refs = metadata.get("biz_flow_refs", metadata.get("biz-flow_refs", []))
            if not scenario_id:
                issues.append(_issue("DOCUMENT_SCENARIO_UNASSIGNED", "scenario id is required", path, title, line_no))
            if not metadata_name:
                issues.append(_issue("DOCUMENT_SCENARIO_UNASSIGNED", "scenario name is required in metadata", path, title, line_no))
            if not metadata_document:
                issues.append(_issue("DOCUMENT_SCENARIO_UNASSIGNED", "scenario document is required in metadata", path, title, line_no))
            elif metadata_document != str(path.relative_to(project)).replace("\\", "/"):
                issues.append(_issue("DOCUMENT_SCENARIO_UNASSIGNED", "metadata document does not match Markdown path", path, title, line_no))
            if not owner:
                issues.append(_issue("DOCUMENT_SCENARIO_UNASSIGNED", "scenario owner is required", path, title, line_no))
                issues.append(_issue("DOCUMENT_OWNERSHIP_AMBIGUOUS", "scenario ownership cannot be inferred", path, title, line_no))
            if not isinstance(refs, list) or not refs:
                issues.append(_issue("DOCUMENT_BIZ_FLOW_REFERENCE_MISSING", "scenario needs at least one biz-flow reference", path, title, line_no))
            if metadata.get("status", "active") != "active":
                issues.append(_issue("DOCUMENT_SYNC_BLOCKED", "scenario status must be active", path, title, line_no))
            scenarios.append({"id": scenario_id, "name": title, "document": str(path.relative_to(project)), "owner": owner, "status": metadata.get("status", "active"), "biz_flow_refs": refs if isinstance(refs, list) else []})
            normalized = [_heading_key(line.lstrip("# ")) for line in block.splitlines() if line.startswith("##")]
            if normalized and _heading_key(title) == normalized[0]:
                normalized = normalized[1:]
            expected = [*(x.casefold() for x in REQUIRED_SECTIONS), *(x.casefold() for x in REQUIRED_EN_SECTIONS)]
            matched = [item for item in normalized if item in expected]
            target = next((variant for variant in (REQUIRED_SECTIONS, REQUIRED_EN_SECTIONS) if sum(item.casefold() in normalized for item in variant) == len(variant)), None)
            if target is None or [item.casefold() for item in target] != [item for item in normalized if item in {x.casefold() for x in target}]:
                issues.append(_issue("DOCUMENT_SYNC_BLOCKED", "required Markdown sections are missing or out of order", path, title, line_no))
            block_lines = block.splitlines()
            section_positions = [(idx, _heading_key(line.lstrip("# "))) for idx, line in enumerate(block_lines) if line.startswith("##")]
            required_keys = {item.casefold() for item in (target or ())}
            for section_index, (position, section_name) in enumerate(section_positions):
                if section_name not in required_keys:
                    continue
                next_position = section_positions[section_index + 1][0] if section_index + 1 < len(section_positions) else len(block_lines)
                content = "\n".join(block_lines[position + 1:next_position]).strip()
                if not content or content.startswith("```") and content.endswith("```") and not content.strip("`").strip():
                    issues.append(_issue("DOCUMENT_SYNC_BLOCKED", f"section {section_name!r} must not be empty", path, title, line_no + position))
            issues.extend(_parse_mermaid(block, path, title, line_no))
            for ref in refs if isinstance(refs, list) else []:
                if error := _reference_error(project, ref, linked):
                    issues.append(_issue("DOCUMENT_BIZ_FLOW_REFERENCE_MISSING", error, path, title, line_no))
    if not list(root.glob("*.md")):
        issues.append(_issue("DOCUMENT_SCENARIO_UNASSIGNED", f"{paths.DOCS_PREFIX.rstrip('/')} must contain at least one Markdown scenario document", root))
    ids = [item["id"] for item in scenarios if item["id"]]
    for duplicate in {item for item in ids if ids.count(item) > 1}:
        files = ", ".join(sorted({item["document"] for item in scenarios if item["id"] == duplicate}))
        issues.append(_issue("DOCUMENT_SCENARIO_DUPLICATED", f"scenario id is duplicated: {duplicate}", files))
    return scenarios, issues


def validate_scenario_artifacts(project: Path, scenarios: list[dict[str, Any]]) -> list[DocumentIssue]:
    """Cross-check generated scenario YAML against the documented scenario index."""
    root = paths.scenarios_root(project)
    if not root.is_dir():
        return [_issue("DOCUMENT_SCENARIO_UNASSIGNED", "generated scenario artifacts are missing", root)] if scenarios else []
    yaml_paths = sorted(path for path in root.rglob("*.yaml") if path.name.endswith("场景定义.yaml"))
    if not yaml_paths and scenarios:
        return [_issue("DOCUMENT_SCENARIO_UNASSIGNED", "no 场景定义.yaml matches the documented scenarios", root)]
    issues: list[DocumentIssue] = []
    by_id: dict[str, tuple[Path, dict[str, Any]]] = {}
    for path in yaml_paths:
        try:
            value = yaml.load(path.read_text(encoding="utf-8"), Loader=_UniqueLoader)
        except (OSError, UnicodeError, yaml.YAMLError) as exc:
            issues.append(_issue("DOCUMENT_SYNC_BLOCKED", f"invalid scenario YAML: {exc}", path))
            continue
        schema_errors = validate_schema(SCENARIO_DOCUMENT_SCHEMA, value)
        if schema_errors or not isinstance(value, dict):
            issues.append(_issue("DOCUMENT_SYNC_BLOCKED", "scenario YAML does not satisfy e2e.scenario schema", path))
            continue
        meta = value.get("meta", {})
        scenario_id = str(meta.get("id", "")).strip() if isinstance(meta, dict) else ""
        if not scenario_id:
            issues.append(_issue("DOCUMENT_SCENARIO_UNASSIGNED", "scenario YAML has no meta.id", path))
            continue
        if scenario_id in by_id:
            issues.append(_issue("DOCUMENT_SCENARIO_DUPLICATED", f"scenario YAML id is duplicated: {scenario_id}", path))
        by_id[scenario_id] = (path, value)
    documented = {str(item.get("id")): item for item in scenarios if item.get("id")}
    for scenario_id, item in documented.items():
        artifact = by_id.get(scenario_id)
        if artifact is None:
            issues.append(_issue("DOCUMENT_SCENARIO_UNASSIGNED", f"scenario YAML is missing for documented id: {scenario_id}", item.get("document", ""), item.get("name", "")))
            continue
        path, value = artifact
        meta = value.get("meta", {})
        if str(meta.get("name", "")).strip() != str(item.get("name", "")).strip():
            issues.append(_issue("DOCUMENT_SYNC_BLOCKED", "scenario YAML name does not match Markdown metadata", path, item.get("name", "")))
        # Markdown active/retired describes document lifecycle. Scenario status
        # describes readiness and is already checked by SCENARIO_DOCUMENT_SCHEMA.
        # An active document can legitimately generate a blocked scenario.
    for scenario_id, (path, _) in by_id.items():
        if scenario_id not in documented:
            issues.append(_issue("DOCUMENT_SCENARIO_UNASSIGNED", f"scenario YAML is not documented: {scenario_id}", path))
    return issues


def _diff(project: Path, old: str, head: str) -> tuple[list[str], list[DocumentIssue]]:
    output, error = _git(project, "diff", "--name-status", old, head)
    if error:
        return [], [_issue("DOCUMENT_INCREMENTAL_UPDATE_REQUIRED", f"cannot compare commits: {error}")]
    changed = [line for line in (output or "").splitlines() if line.strip()]
    return changed, []


def _is_source_change(path: str) -> bool:
    """Treat unknown committed files as source-impacting until classified."""

    normalized = path.replace("\\", "/").lstrip("./")
    generated_prefixes = (
        "qa/", paths.DOCS_PREFIX, paths.ANALYSIS_PREFIX, paths.SCENARIOS_PREFIX, paths.ARTIFACTS_PREFIX,
        paths.CHECKS_PREFIX, paths.SHARED_PREFIX, paths.STATE_PREFIX, paths.DOCUMENT_STATE_PREFIX,
    )
    if normalized.startswith(generated_prefixes):
        return normalized.startswith("docs/biz-flow/")
    if normalized == paths.VERSION_LOCK:
        return False
    return True


def _snapshot_text(project: Path, commit: str | None, path: Path) -> str:
    if commit:
        value, error = _git(project, "show", f"{commit}:{path.as_posix()}")
        return value or "" if error is None else ""
    try:
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def _analyze_impact(
    project: Path,
    changed_paths: list[str],
    scenarios: list[dict[str, Any]],
    *,
    commit: str | None = None,
    affected_scenarios: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Collect source-level evidence for callers, callees and shared flows."""
    tracked, _ = _git(project, "ls-tree", "-r", "--name-only", commit) if commit else _git(project, "ls-files")
    corpus = [Path(item) for item in (tracked or "").splitlines() if item]
    evidence: list[dict[str, Any]] = []
    for changed in changed_paths:
        path = Path(changed)
        source = _snapshot_text(project, commit, path)
        symbols = re.findall(r"\b(?:def|class|function)\s+([A-Za-z_]\w*)", source)
        tokens = {path.stem.casefold(), *[item.casefold() for item in symbols]}
        callers: list[str] = []
        callees: list[str] = []
        shared: list[str] = []
        for candidate in corpus:
            if candidate.as_posix() == path.as_posix():
                continue
            text = _snapshot_text(project, commit, candidate)
            if not text:
                continue
            if any(re.search(rf"\b{re.escape(token)}\b", text, re.I) for token in tokens if token):
                target = candidate.as_posix()
                if candidate.parts and candidate.parts[0] == "docs" and "biz-flow" in candidate.parts:
                    shared.append(target)
                elif candidate.suffix.casefold() in {".py", ".js", ".ts", ".java", ".go", ".rs"}:
                    callers.append(target)
                else:
                    callees.append(target)
        joined = source.casefold()
        checked_layers = ["callers", "callees", "shared_services", "state_models", "persistence", "async_chain", "biz_flow"]
        detected_layers = {
            "state_models": bool(re.search(r"\b(status|state|transition|order_status|package_status)\b", joined)),
            "persistence": bool(re.search(r"\b(sql|select|insert|update|delete|database|repository|transaction|lock|idempot)\b", joined)),
            "async_chain": bool(re.search(r"\b(message|queue|event|consumer|producer|retry|task|job|async|schedule)\b", joined)),
            "biz_flow": path.as_posix().startswith("docs/biz-flow/") or bool(shared),
        }
        evidence.append({
            "changed_file": changed,
            "symbols": sorted(symbols),
            "callers": sorted(callers),
            "callees": sorted(callees),
            "shared_services_and_biz_flow": sorted(shared),
            "checked_layers": checked_layers,
            "detected_layers": sorted(layer for layer, detected in detected_layers.items() if detected),
            "affected_scenarios": sorted(affected_scenarios or {item["id"] for item in scenarios}),
        })
    return evidence


def run_document_gate(project: Path, command: str, *, allow_initial: bool = False, linked: biz_flow.Link | None = None) -> GateReport:
    report = GateReport()
    state = _load_state(project)
    try:
        if linked is None:
            linked = select_biz_flow(project, None, None)
    except DevflowError as exc:
        report.issues.append(_issue(exc.code, str(exc)))
        return report
    baseline, issues = validate_baseline(project)
    report.recorded_commit = baseline
    report.clean = not bool(_git(project, "status", "--porcelain")[0] or "")
    scenarios, markdown_issues = validate_markdown(project, linked=linked) if linked is not None else validate_markdown(project)
    report.scenarios = scenarios
    report.issues.extend(markdown_issues)
    if command != "init" and linked is not None and state.get("candidates") and not _candidate_refs_valid(project, state["candidates"], linked):
        report.issues.append(_issue("DOCUMENT_BIZ_FLOW_REFERENCE_MISSING", "现有需求引用必须匹配所选服务的已验收文档"))
    status = state.get("status", "missing")
    # A first native run has no accepted baseline yet. Its normal check/collect
    # path must remain reachable; advance_baseline still requires acceptance.
    try:
        can_check_native = command == "check" and status == "generated" and any(
            isinstance(item.get("generation", {}).get("host_task"), dict)
            for item in _native_scenarios(project)
        )
    except (OSError, ValueError, TypeError, yaml.YAMLError):
        can_check_native = False
    report.issues.extend(_state_issues(project, state))
    if command in {"check", "run", "source-status"} and status == "generated":
        report.issues.extend(validate_scenario_artifacts(project, scenarios))
    if issues:
        report.issues.extend(issues)
        docs_root = paths.docs_root(project)
        can_generate_confirmed = command == "generate" and status == "confirmed" and docs_root.is_dir() and any(docs_root.glob("*.md")) and all(item.code == "DOCUMENT_BASELINE_MISSING" for item in issues)
        if (
            (allow_initial or can_generate_confirmed) and any(item.code == "DOCUMENT_BASELINE_MISSING" for item in issues)
            or can_check_native and all(item.code == "DOCUMENT_BASELINE_MISSING" for item in issues)
        ):
            report.issues = [item for item in report.issues if item.code != "DOCUMENT_BASELINE_MISSING"]
            if allow_initial and not list(docs_root.glob("*.md")):
                report.issues = [item for item in report.issues if item.code != "DOCUMENT_SCENARIO_UNASSIGNED"]
            report.state = "missing"
        else:
            report.state = "missing"
            if not allow_initial and status in {"draft", "awaiting_confirmation", "missing"}:
                report.issues.append(_issue("DOCUMENT_CONFIRMATION_REQUIRED", f"document state {status} requires confirmation"))
            return report
    report.state = status
    if baseline is None:
        report.current_commit = _git(project, "rev-parse", "HEAD")[0]
        if not allow_initial and status not in {"confirmed" if command == "generate" else "generated"}:
            report.issues.append(_issue("DOCUMENT_CONFIRMATION_REQUIRED", f"document state {status} cannot run {command}"))
            return report
        if (command != "generate" or status != "confirmed") and not can_check_native:
            return report
    if not allow_initial:
        required = {"generate": {"confirmed", "generated"}, "init": {"draft", "awaiting_confirmation", "confirmed", "generated"}}.get(command, {"generated"})
        if status not in required:
            report.issues.append(_issue("DOCUMENT_CONFIRMATION_REQUIRED", f"document state {status} cannot run {command}"))
    report.state = status
    head, head_error = _git(project, "rev-parse", "HEAD")
    report.current_commit = head
    if head_error:
        report.issues.append(_issue("DOCUMENT_BASELINE_INVALID", f"cannot read HEAD: {head_error}")); return report
    if baseline and baseline != head:
        diff_paths, diff_issues = _diff(project, baseline, head)
        report.issues.extend(diff_issues)
        for item in diff_paths:
            status, _, filename = item.partition("\t")
            bucket = report.deleted if status.startswith("D") else report.added if status.startswith("A") else report.modified
            bucket.append(filename or item)
        changed_paths = report.modified + report.deleted + report.added
        state["pending_changes"] = {
            "added": report.added,
            "modified": report.modified,
            "deleted": report.deleted,
            "current_commit": head,
        }
        _save_state(project, state)
        deleted_docs = [path for path in report.deleted if path.startswith(paths.DOCS_PREFIX) and path.endswith(".md")]
        added_docs = [path for path in report.added if path.startswith(paths.DOCS_PREFIX) and path.endswith(".md")]
        if deleted_docs:
            report.issues.append(_issue("DOCUMENT_CONFIRMATION_REQUIRED", f"deleted scenario documents require confirmation: {', '.join(deleted_docs)}"))
        if added_docs and status not in {"confirmed", "generated"}:
            report.issues.append(_issue("DOCUMENT_OWNERSHIP_AMBIGUOUS", f"new scenario documents require ownership confirmation: {', '.join(added_docs)}"))
        report.affected_scenarios = [item["id"] for item in scenarios if any(item["document"] in path for path in changed_paths)]
        source_changes = [path for path in changed_paths if _is_source_change(path)]
        if source_changes and scenarios:
            declared_affected: set[str] = set()
            try:
                from .source_versions import source_version_results

                _, source_results = source_version_results(project)
                declared_affected = {
                    str(item.get("scenario_id"))
                    for item in source_results
                    if item.get("outcome") in {"affected", "full_rediscovery_required", "dirty_review_required"}
                    and item.get("scenario_id")
                }
            except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError):
                declared_affected = set()
            scenario_ids = {item["id"] for item in scenarios}
            affected = declared_affected & scenario_ids or scenario_ids
            report.impact_analysis = _analyze_impact(
                project,
                source_changes,
                scenarios,
                commit=head,
                affected_scenarios=affected,
            )
            report.affected_scenarios = sorted({*report.affected_scenarios, *affected})
            e2e_docs_changed = any(path.startswith(paths.DOCS_PREFIX) and path.endswith(".md") for path in changed_paths)
            if not e2e_docs_changed:
                report.issues.append(_issue("DOCUMENT_INCREMENTAL_UPDATE_REQUIRED", "source changes require updated e2e Markdown and review", project / source_changes[0]))
        if not report.affected_scenarios and not source_changes and not report.issues:
            report.no_document_impact = diff_paths
    dirty, _ = _git(project, "status", "--porcelain")
    dirty_paths = [
        line[3:] for line in (dirty or "").splitlines()
        if len(line) > 3
        and not line[3:].startswith((paths.E2E_PREFIX, "qa/", "docs/e2e/", ".devflow/", "artifacts/", "discovery/", "analysis/"))
    ]
    if dirty_paths:
        report.dirty_source_paths = dirty_paths[:20]
        if command != "source-status":
            for dirty_path in dirty_paths[:20]:
                report.issues.append(_issue("DOCUMENT_RELEVANT_DIRTY_SOURCE", "uncommitted source change", project / dirty_path))
    report.baseline_pending = bool(report.allowed and (baseline is None or baseline != head) and not dirty_paths)
    return report


def _native_scenarios(project: Path) -> list[dict[str, Any]]:
    """Required ownership cannot be erased through editable scenario metadata."""
    result = []
    scopes = set()
    for path in sorted(paths.scenarios_root(project).glob("*/场景定义.yaml")):
        definition = yaml.load(path.read_text(encoding="utf-8"), Loader=_UniqueLoader)
        if not isinstance(definition, dict) or not isinstance(definition.get("generation", {}), dict):
            raise ValueError("invalid scenario generation metadata")
        result.append(definition)
        scopes.add(paths.scenario_scope(path.parent.name))
    if len(result) > 1:
        return result
    native = [definition for definition in result if definition.get("generation", {}).get("host_task") is not None
              or definition.get("generation", {}).get("mode") in {"delegated", "sequential_degraded"}]
    if native or not result:
        return native
    # A previously delegated single scenario still requires its authoritative
    # task binding. A never-delegated single scenario keeps its existing flow.
    from ...core.schema import get_schema
    from .host import _load, _run_path, digest

    project = project.resolve()
    for path in sorted(_run_path(project, "ownership-check").parent.parent.glob("*/manifest.json")):
        manifest = _load(path)
        if manifest.get("project_root") != str(project):
            continue
        if validate_schema(get_schema("python-api.e2e.host-run")["document"], manifest):
            raise ValueError("invalid authoritative scenario-owner run")
        for task in manifest["tasks"]:
            if (task["task_sha256"] != digest({key: value for key, value in task.items() if key != "task_sha256"})
                    or task["run_id"] != manifest["run_id"] or task["input_sha256"] != manifest["input_sha256"]
                    or task["project_root"] != str(project)):
                raise ValueError("authoritative scenario-owner task binding changed")
            if task["write_scope"] in scopes:
                return result
    return []


def advance_baseline(project: Path, report: GateReport) -> bool:
    """Advance the lock only after the caller's downstream gate has passed."""
    if not report.allowed or not report.baseline_pending or not report.current_commit:
        return False
    try:
        native = _native_scenarios(project)
        if native:
            from .host import _run_path, _tree, ownership_errors
            from .runner import _contract_inputs, _discovery_inputs, _gate_session_errors, _seal_errors
            from .static_checks import static_errors

            if any(ownership_errors(project, definition=definition) for definition in native):
                return False
            # A previously accepted run cannot approve changed requirement docs.
            # Reuse its frozen snapshot; do not add a second document lock.
            current_documents = {paths.DOCS_PREFIX + key: value for key, value in _tree(paths.docs_root(project)).items()}
            for definition in native:
                reference = definition["generation"]["host_task"]
                manifest = json.loads(_run_path(project, reference["run_id"]).read_text(encoding="utf-8"))
                frozen_documents = {key: value for key, value in manifest["readonly_snapshot"].items() if key.startswith(paths.DOCS_PREFIX)}
                if frozen_documents != current_documents:
                    return False
            if _gate_session_errors(project, "complete"):
                return False
            for gate, inputs in (
                ("discovery", _discovery_inputs(project)),
                ("contracts", _contract_inputs(project, None)),
                ("static", _contract_inputs(project, None)),
            ):
                if _seal_errors(project, gate, inputs):
                    return False
            if static_errors(project):
                return False
    except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError):
        return False
    try:
        value = e2e_lock.require_section(project)
    except DevflowError:
        return False
    value["document_baseline"] = {"git_commit": report.current_commit}
    e2e_lock.write_section(project, value)
    state = _load_state(project)
    if state:
        state.pop("pending_changes", None)
        _save_state(project, state)
    return True


def _candidate(requirements: list[str], sources: list[dict[str, str]] | None = None) -> list[dict[str, Any]]:
    sources = sources or []
    refs_by_requirement: list[list[dict[str, str]]] = []
    for index, _ in enumerate(requirements):
        source = sources[index] if index < len(sources) else {}
        value = str(source.get("value", ""))
        if source.get("type") == "biz-flow" and "#" in value:
            file_name, section = value.split("#", 1)
            refs_by_requirement.append([{"file": file_name, "section": section}])
        else:
            refs_by_requirement.append([])
    return [{
        "id": f"E2E_CANDIDATE_{index:03d}",
        "name": requirement,
        "document": "",
        "objective": requirement,
        "business_entry": f"documented entry for requirement: {requirement}",
        "preconditions": ["test environment is available", "required business data is prepared"],
        "test_data": [f"inputs required by: {requirement}"],
        "key_steps": ["invoke the documented business entry", "observe the protocol response", "verify persistence and delivery effects"],
        "expected_results": [f"protocol result satisfies: {requirement}"],
        "exceptions_and_compensation": ["record protocol failure", "apply the documented compensation or retry policy"],
        "biz_flow_refs": refs_by_requirement[index - 1],
        "mermaid": "sequenceDiagram\n    autonumber\n    actor Client\n    participant Service\n    activate Client\n    Client->>Service: invoke business entry\n    activate Service\n    alt 分支1：协议成功\n        Service-->>Client: 协议成功，结果已落库，通知已投递\n    else 分支2：协议失败\n        Service-->>Client: 协议失败，结果未落库，通知未投递\n    end\n    deactivate Service\n    deactivate Client",
        "owner": "pending_confirmation",
    } for index, requirement in enumerate(requirements, 1)]


def initialize_document_state(project: Path, requirements: list[str] | None = None, *, sources: list[dict[str, str]] | None = None, confirm: bool = False, reject: bool = False, summary: str = "", linked: biz_flow.Link | None = None) -> dict[str, Any]:
    state = _load_state(project)
    if linked is None and state.get("biz_flow") is not None:
        linked = biz_flow.recheck(state["biz_flow"])
    if requirements:
        fingerprint = _fingerprint(requirements)
        source_head = _git(project, "rev-parse", "HEAD")[0]
        requirement_sources = sources or [{"type": "user", "value": item} for item in requirements]
        candidates = _candidate(requirements, requirement_sources)
        state = {"status": "awaiting_confirmation", "requirements": requirements, "requirement_sources": requirement_sources, "candidates": candidates, "candidate_fingerprint": _fingerprint(candidates), "input_fingerprint": fingerprint, "source_fingerprint": _fingerprint(source_head or requirements)}
    elif not state:
        state = {"status": "draft", "requirements": [], "requirement_sources": [], "candidates": [], "candidate_fingerprint": _fingerprint([]), "input_fingerprint": _fingerprint([]), "source_fingerprint": _fingerprint([])}
    if linked is not None:
        state["biz_flow"] = linked[0]
    if confirm and state.get("candidates"):
        missing_refs = [item for item in state.get("candidates", []) if not item.get("biz_flow_refs")]
        candidate_fingerprint = _fingerprint(state.get("candidates", []))
        current_head = _git(project, "rev-parse", "HEAD")[0]
        source_fingerprint = _fingerprint(current_head or state.get("requirements", []))
        if missing_refs or not _candidate_refs_valid(project, state.get("candidates", []), linked):
            state["status"] = "awaiting_confirmation"
            state["rejected_at"] = datetime.now(timezone.utc).isoformat()
            state["rejection_summary"] = "each candidate needs a real confirmed biz-flow file and section"
        elif candidate_fingerprint != state.get("candidate_fingerprint") or source_fingerprint != state.get("source_fingerprint"):
            state["status"] = "awaiting_confirmation"
            state["rejected_at"] = datetime.now(timezone.utc).isoformat()
            state["rejection_summary"] = "candidate or source inputs changed; regenerate draft before confirmation"
        else:
            state["status"] = "confirmed"
            state["confirmed_at"] = datetime.now(timezone.utc).isoformat()
            state["confirmation_summary"] = summary or "user confirmed candidate scenarios"
    if reject:
        state["status"] = "draft"
        state["rejected_at"] = datetime.now(timezone.utc).isoformat()
        state["rejection_summary"] = summary or "candidate scenarios rejected; regenerate before confirmation"
    _save_state(project, state)
    return state


def mark_generated(project: Path, *, linked: biz_flow.Link | None = None) -> dict[str, Any]:
    state = _load_state(project)
    if state.get("status") == "confirmed" or linked is not None and state.get("status") == "generated":
        state["status"] = "generated"
        if linked is not None:
            state["biz_flow"] = linked[0]
        _save_state(project, state)
    return state


__all__ = ["DocumentIssue", "GateReport", "advance_baseline", "initialize_document_state", "mark_generated", "run_document_gate", "validate_baseline", "validate_markdown"]
