"""Entry directory and canonical-fact Markdown rendering."""
from __future__ import annotations
import re
import shutil
import subprocess
import tempfile
import hashlib
import json
import os
import xml.etree.ElementTree as ET
from dataclasses import replace
from pathlib import Path
from ..core.artifacts import write_json, state_root
from ..core.redaction import redact
from ..core.sequence import (Activations, TECHNICAL_ROLES, ensure_sequence_layout, participant_declaration,
                             validate_sequence, wrap_sequence_labels)
from ..core.schema import BIZ_FLOW_MODULE_MAP_SCHEMA, BIZ_FLOW_SCHEMA_VERSION, validate_schema
from .models import EntryPoint, ScanResult
from .evidence import FACT_ARRAYS, canonical_source_hash, digest, trim_cache
from .git import committed_text
from .activation import normalize_business_activations
from .sequence_spacing import add_preactivation_headroom


# Renderer work is keyed by diagram content.  A process-local cache keeps
# repeated check/verify passes from invoking Mermaid for the same graph.
_MERMAID_CACHE: dict[str, tuple[str, ...]] = {}


def confirmation_signature(markdown):
    fingerprint = re.search(r'<!-- devflow:source-fingerprint value="([^"]+)" -->', markdown)
    commit = re.search(r"^Git 版本：([0-9a-f]+)$", markdown, re.M)
    modules = sorted((name, file, tuple(sorted(_split_entry_ids(ids)))) for name, file, ids in re.findall(
        r'<!--\s*devflow:module\s+name="([^"]+)"\s+file="([^"]+)"\s+entries="([^"]*)"\s*-->', markdown))
    exclusions = sorted(re.findall(r'<!--\s*devflow:exclude\s+id="([^"]+)"\s+reason="([^"]+)"\s+evidence="([^"]+)"\s*-->', markdown))
    assessments, _ = _registration_assessments(markdown)
    return digest([commit[1] if commit else None, fingerprint[1] if fingerprint else None,
                   modules, exclusions, assessments])


def confirmation_valid(markdown):
    binding = re.search(r'<!-- devflow:confirmation value="([^"]+)" -->', markdown)
    return bool(binding and binding[1] == confirmation_signature(markdown)
                and "<!-- devflow:module-confirmed -->" in markdown)


def registration_assessment_id(target_commit: str, file: str, line: int) -> str:
    """生成与固定提交、注册位置绑定的复核 ID。"""
    normalized = file.replace("\\", "/")
    value = f"{target_commit}\0{normalized}\0{line}".encode("utf-8")
    return "RA-" + hashlib.sha256(value).hexdigest()[:24]


def _registration_assessments(markdown: str) -> tuple[list[dict], list[str]]:
    marker = re.search(r"<!--\s*devflow:registration-assessments\s+(.+?)\s*-->", markdown)
    if not marker:
        return [], []
    try:
        value = json.loads(marker.group(1))
    except (TypeError, ValueError, json.JSONDecodeError):
        return [], ["REGISTRATION_ASSESSMENTS_INVALID_JSON"]
    if not isinstance(value, list):
        return [], ["REGISTRATION_ASSESSMENTS_INVALID"]
    invalid = any(not isinstance(item, dict) for item in value)
    return [item for item in value if isinstance(item, dict)], ["REGISTRATION_ASSESSMENTS_INVALID"] if invalid else []


def validate_registration_assessments(scan: ScanResult, markdown: str, *, require_complete: bool = False) -> dict:
    """校验入口注册复核，并返回应用复核后的覆盖视图。

    复核只允许关闭固定提交上、固定位置的候选注册；判定为入口时必须
    重新 discover，不能在总览中直接追加业务入口。
    """
    assessments, errors = _registration_assessments(markdown)
    gaps = {}
    for item in scan.coverage_gaps:
        if not isinstance(item, dict):
            continue
        try:
            line = int(item.get("line", 0))
        except (TypeError, ValueError):
            line = 0
        gaps[(str(item.get("file")), line)] = item
    by_location: dict[tuple[str, int], dict] = {}
    closed: set[tuple[str, int]] = set()
    known_files = {str(item).replace("\\", "/") for item in scan.files}
    for assessment in assessments:
        file = str(assessment.get("file") or "").replace("\\", "/")
        line = assessment.get("line")
        location = (file, line if isinstance(line, int) else 0)
        if location in by_location:
            errors.append(f"REGISTRATION_ASSESSMENT_DUPLICATE: {file}:{line}")
            continue
        by_location[location] = assessment
        expected_id = registration_assessment_id(scan.git.target, file, line) if isinstance(line, int) else ""
        if assessment.get("assessment_id") != expected_id:
            errors.append(f"REGISTRATION_ASSESSMENT_ID_INVALID: {file}:{line}")
        if assessment.get("target_commit") != scan.git.target:
            errors.append(f"REGISTRATION_ASSESSMENT_COMMIT_MISMATCH: {file}:{line}")
        if assessment.get("source_fingerprint") != scan.source_fingerprint:
            errors.append(f"REGISTRATION_ASSESSMENT_FINGERPRINT_MISMATCH: {file}:{line}")
        if file not in known_files or not isinstance(line, int) or not 1 <= line <= scan.source_lines.get(file, 0):
            errors.append(f"REGISTRATION_ASSESSMENT_LOCATION_INVALID: {file}:{line}")
        reason = str(assessment.get("reason") or "").strip()
        if not reason:
            errors.append(f"REGISTRATION_ASSESSMENT_REASON_MISSING: {file}:{line}")
        proofs = assessment.get("evidence_refs")
        valid_proof = False
        if not isinstance(proofs, list) or not proofs:
            errors.append(f"REGISTRATION_ASSESSMENT_EVIDENCE_MISSING: {file}:{line}")
            proofs = []
        assessment_proof_ids: set[str] = set()
        for proof in proofs:
            if not isinstance(proof, dict):
                errors.append(f"REGISTRATION_ASSESSMENT_EVIDENCE_INVALID: {file}:{line}")
                continue
            required = {"evidence_id", "file", "line", "end_line", "content_hash", "declaration_id"}
            if not required <= set(proof):
                errors.append(f"REGISTRATION_ASSESSMENT_EVIDENCE_INVALID: {file}:{line}")
                continue
            if not str(proof.get("evidence_id") or "").strip() or not str(proof.get("declaration_id") or "").strip():
                errors.append(f"REGISTRATION_ASSESSMENT_EVIDENCE_INVALID: {file}:{line}")
                continue
            proof_file = str(proof.get("file") or "").replace("\\", "/")
            start, end = proof.get("line"), proof.get("end_line")
            if (proof_file not in known_files or not isinstance(start, int) or not isinstance(end, int)
                    or not 1 <= start <= end <= scan.source_lines.get(proof_file, 0)):
                errors.append(f"REGISTRATION_ASSESSMENT_EVIDENCE_LOCATION_INVALID: {file}:{line}")
                continue
            try:
                source = committed_text(scan.root, scan.git.target, proof_file)
            except (OSError, RuntimeError, ValueError):
                source = None
            if source is None:
                errors.append(f"REGISTRATION_ASSESSMENT_EVIDENCE_SOURCE_INVALID: {proof_file}")
                continue
            try:
                content_hash = canonical_source_hash(source, start, end)
            except ValueError:
                errors.append(f"REGISTRATION_ASSESSMENT_EVIDENCE_LOCATION_INVALID: {file}:{line}")
                continue
            if content_hash != proof.get("content_hash"):
                errors.append(f"REGISTRATION_ASSESSMENT_EVIDENCE_HASH_MISMATCH: {proof_file}:{start}")
                continue
            evidence_id = str(proof.get("evidence_id") or "")
            if not evidence_id or evidence_id in assessment_proof_ids:
                errors.append(f"REGISTRATION_ASSESSMENT_EVIDENCE_DUPLICATE: {file}:{line}")
            assessment_proof_ids.add(evidence_id)
            valid_proof = valid_proof or (proof_file == file and start <= line <= end if isinstance(line, int) else False)
        conclusion = assessment.get("conclusion")
        if conclusion == "entry":
            errors.append(f"REGISTRATION_ASSESSMENT_ENTRY_REDISCOVER_REQUIRED: {file}:{line}")
        elif conclusion == "not_an_entry" and valid_proof and location in gaps:
            closed.add(location)
        elif conclusion == "not_an_entry" and location not in gaps:
            errors.append(f"REGISTRATION_ASSESSMENT_NOT_CANDIDATE: {file}:{line}")
        elif conclusion not in {"entry", "not_an_entry"}:
            errors.append(f"REGISTRATION_ASSESSMENT_CONCLUSION_INVALID: {file}:{line}")
    for location in sorted(gaps):
        if location not in by_location:
            errors.append(f"REGISTRATION_ASSESSMENT_MISSING: {location[0]}:{location[1]}")
    residual = [item for location, item in gaps.items() if location not in closed]
    if require_complete and residual:
        errors.append("REGISTRATION_COVERAGE_UNRESOLVED")
    unresolved = [finding for finding in scan.unresolved
                  if not any(location in closed and str(finding).startswith(f"{location[0]}:{location[1]}:")
                             for location in gaps)]
    audit = []
    for item in scan.registration_audit:
        copy = dict(item)
        location = (str(copy.get("file")), int(copy.get("line", 0)))
        if location in closed:
            copy["status"] = "excluded"
            copy["reason"] = "Agent 固定提交证据确认该注册不是业务入口"
        audit.append(copy)
    view = replace(scan, coverage_gaps=residual, unresolved=unresolved, registration_audit=audit)
    return {"errors": sorted(set(errors)), "assessments": assessments, "closed": closed,
            "residual": residual, "scan": view}


def write_discovery(scan: ScanResult, docs_root: Path) -> tuple[Path, Path]:
    """Shallow registration inventory; never promotes behavior completion."""
    docs_root.mkdir(parents=True, exist_ok=True)
    candidates = list(scan.all_entries or scan.entries)
    overview = docs_root / "业务流程覆盖总览.md"
    reviewed = overview.read_text(encoding="utf-8") if overview.exists() else ""
    metadata = {}
    for raw in re.findall(r"<!-- devflow:module-meta (.+?) -->", reviewed):
        try:
            item = json.loads(raw)
            metadata[item["name"]] = item
        except (ValueError, KeyError, TypeError):
            raise ValueError("MODULE_METADATA_INVALID: repair the overview module-meta block")
    descriptions = {}
    for row in reviewed.splitlines():
        cells = [cell.strip() for cell in row.strip("|").split("|")]
        if row.startswith("| ") and len(cells) == 3 and cells[-1].isdigit():
            descriptions[cells[0]] = cells[1].replace("\\|", "|")
    owners, filenames = {}, {}
    for name, filename, raw in re.findall(r'<!--\s*devflow:module\s+name="([^"]+)"\s+file="([^"]+)"\s+entries="([^"]*)"\s*-->', reviewed):
        filenames[name] = filename
        owners.update({entry_id: name for entry_id in _split_entry_ids(raw)})
    exclusions = {}
    ids = {e.entry_id for e in candidates}
    for entry_id, reason, proof in re.findall(r'<!--\s*devflow:exclude\s+id="([^"]+)"\s+reason="([^"]+)"\s+evidence="([^"]+)"\s*-->', reviewed):
        if entry_id in ids:
            exclusions[entry_id] = {"candidate": entry_id, "reason": reason, "evidence": [proof]}
    for entry in candidates:
        reason = entry.exclusion_reason or _non_business_reason(entry)
        if reason and entry.entry_id not in exclusions:
            exclusions[entry.entry_id] = {"candidate": entry.entry_id, "reason": reason,
                "evidence": [f"{entry.file}:{entry.line}"], "module": entry.module}
    groups = {}
    for entry in candidates:
        if entry.entry_id not in exclusions:
            groups.setdefault(owners.get(entry.entry_id, entry.module), []).append(entry)
    modules = []
    renames = []
    for i, (name, entries) in enumerate(sorted(groups.items())):
        title = _module_function_summary(name, entries)
        filename = filenames.get(name, _chinese_module_filename(i, title))
        prior = metadata.get(name, next((m for m in metadata.values() if set(m["entry_ids"]) == {e.entry_id for e in entries}), {}))
        if prior.get("file") and prior["file"] != filename:
            renames.append((prior["file"], filename))
        modules.append({**prior, "name": name, "display_name": prior.get("display_name", _display(name)), "file": filename,
            "entry_ids": sorted(e.entry_id for e in entries),
            "rationale": prior.get("rationale", f"依据入口注册和业务归属确认：{name}。"),
            "responsibility": descriptions.get(Path(filename).stem, prior.get("responsibility", _module_business_description(entries, candidates)))})
    fingerprint = re.search(r'<!-- devflow:source-fingerprint value="([^"]+)" -->', reviewed)
    confirmed = bool(fingerprint and fingerprint[1] == scan.source_fingerprint
                     and f"Git 版本：{scan.git.target}\n" in reviewed and confirmation_valid(reviewed))
    # 注册复核是持久化的协调输入，同时写入模块映射和总览注释；它不会
    # 改写发现事实或静默新增入口。有效的 ``not_an_entry`` 复核会在清单中
    # 体现为已关闭的覆盖缺口。
    marker_commit = re.search(r"^Git 版本：([0-9a-f]+)$", reviewed, re.M)
    marker_fingerprint = re.search(r'<!-- devflow:source-fingerprint value="([^"]+)" -->', reviewed)
    same_snapshot = bool(marker_commit and marker_commit[1] == scan.git.target and marker_fingerprint
                         and marker_fingerprint[1] == scan.source_fingerprint)
    raw_assessments, marker_errors = _registration_assessments(reviewed)
    if marker_errors:
        raise ValueError("REGISTRATION_ASSESSMENT_INVALID: " + "; ".join(marker_errors))
    if raw_assessments and same_snapshot:
        assessment_result = validate_registration_assessments(scan, reviewed)
        # ``entry`` 复核明确要求重建清单。discover 被调用后消费该指令并
        # 写入新总览；它不能作为隐藏入口继续留在复核块中。
        rediscover = any(item.get("conclusion") == "entry" for item in raw_assessments)
        if assessment_result["errors"] and not rediscover:
            raise ValueError("REGISTRATION_ASSESSMENT_INVALID: " + "; ".join(assessment_result["errors"]))
        if not rediscover:
            raw_assessments = assessment_result["assessments"]
            scan = assessment_result["scan"]
        else:
            raw_assessments = []
    elif not same_snapshot:
        # 复核证据绑定源码快照。目标提交变化后从干净的注册复核开始，不能
        # 继承旧结论。
        raw_assessments = []
    mapping = {"schema_version": int(BIZ_FLOW_SCHEMA_VERSION), "source_fingerprint": scan.source_fingerprint,
        "effective_git": scan.git.target, "confirmed": confirmed, "modules": modules,
        "exclusions": list(exclusions.values()), "registration_assessments": raw_assessments}
    errors = validate_schema(BIZ_FLOW_MODULE_MAP_SCHEMA, mapping)
    if errors:
        raise ValueError("MODULE_MAP_INVALID: " + "; ".join(errors))
    for previous, current in renames:
        if not all(_is_chinese_module_filename(name) for name in (previous, current)):
            raise ValueError("MODULE_FILENAME_INVALID: use a numbered module filename inside docs/biz-flow")
        old, new = docs_root / previous, docs_root / current
        if old.is_symlink() or new.is_symlink():
            raise ValueError("MODULE_FILENAME_UNSAFE: module paths cannot be aliases")
        if old.is_file():
            if new.exists():
                raise ValueError(f"MODULE_FILENAME_CONFLICT: {previous} -> {current}; preserve one reviewed file before retrying")
            old.replace(new)
    source = {"schema_version": int(BIZ_FLOW_SCHEMA_VERSION), "source_fingerprint": scan.source_fingerprint,
        "source_commit": scan.git.target, "entries": [{"entry_id": e.entry_id, "source_evidence": e.source_evidence}
        for e in candidates], "unresolved": scan.unresolved}
    discovery_path = write_json(docs_root / "biz-flow-discovery.json", source)
    module_path = write_json(docs_root / "biz-flow-modules.json", mapping)
    directives = [f'<!-- devflow:module name="{m["name"]}" file="{m["file"]}" entries="{",".join(m["entry_ids"])}" -->' for m in modules]
    directives += [f'<!-- devflow:exclude id="{e["candidate"]}" reason="{e["reason"]}" evidence="{e["evidence"][0]}" -->' for e in exclusions.values()]
    directives += ["<!-- devflow:module-meta " + json.dumps(m, ensure_ascii=False, sort_keys=True).replace("<", "\\u003c").replace(">", "\\u003e") + " -->" for m in modules]
    lines = ["# 业务流程覆盖总览", "", f"Git 版本：{scan.git.target}", "",
        f"工作区状态：{'包含未提交变更，分析使用提交快照' if scan.git.dirty else '指定提交快照'}", "",
        f'<!-- devflow:source-fingerprint value="{scan.source_fingerprint}" -->',
        '<!-- devflow:ownership-policy value="business-domain" -->', "",
        f"模块划分状态：{'已确认' if confirmed else '待用户确认'}", "", *readable_inventory(scan, mapping),
        "", analysis_status_overview(scan, mapping, docs_root),
        "", "<!-- devflow:machine-map -->", *directives]
    if raw_assessments:
        lines.append("<!-- devflow:registration-assessments " + json.dumps(raw_assessments, ensure_ascii=False, sort_keys=True)
                    .replace("<", "\\u003c").replace(">", "\\u003e") + " -->")
    if confirmed:
        lines.append("<!-- devflow:module-confirmed -->")
        lines.append(f'<!-- devflow:confirmation value="{confirmation_signature(chr(10).join(lines))}" -->')
    overview.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return discovery_path, module_path


def fact_index(facts):
    return {f["fact_id"]: f for array in FACT_ARRAYS for f in facts[array]}


# 生命线显示预算：按显示宽度计算，CJK 记 2、其余记 1。
# 单行放不下时在组件身份前折行，折行后每行不超过 _LIFELINE_LINE_WIDTH；
# 预算只决定单行或折行，真实排版仍以 scripts/verify-layout.mjs 的浏览器测量为准。
_LIFELINE_SINGLE_LINE = 40
_LIFELINE_LINE_WIDTH = 24
_LIFELINE_LABEL_CHARS = 16
_BARE_ARM_KEYWORDS = {"else", "and"}
_DECLARATION_RE = re.compile(r"^(\s*)(participant|actor)\s+(\S+)\s+as\s+(.*)$")


def _is_wide(char: str) -> bool:
    code = ord(char)
    return (0x1100 <= code <= 0x115F or 0x2E80 <= code <= 0xA4CF or 0xAC00 <= code <= 0xD7A3
            or 0xF900 <= code <= 0xFAFF or 0xFE30 <= code <= 0xFE6F or 0xFF00 <= code <= 0xFF60
            or 0xFFE0 <= code <= 0xFFE6 or 0x20000 <= code <= 0x3FFFD)


def _display_width(text: str) -> int:
    return sum(2 if _is_wide(char) else 1 for char in text)


def _identity_tokens(text: str) -> list[str]:
    """按中文单字、ASCII 词和连字符切分，优先在语义边界折行。"""
    tokens = re.findall(r"[\u3400-\u9fff]|[^\u3400-\u9fff\s]+", text)
    result: list[str] = []
    for token in tokens:
        if len(token) <= 1 or all(_is_wide(char) for char in token):
            result.append(token)
            continue
        # 长 ASCII 标识优先按连字符拆，避免把单词从中间截断。
        parts = re.findall(r"[^-]+-?", token) if "-" in token else [token]
        result.extend(parts)
    return result


def _wrap_identity(text: str, max_chars: int, max_width: int) -> list[str]:
    """折行时保留完整身份：不拆 ASCII 词、不在词中间断开、不产生空片段。"""
    chunks: list[str] = []
    current, width = "", 0
    for token in _identity_tokens(text):
        if not token:
            continue
        token_width = _display_width(token)
        if token_width > max_width or len(token) > max_chars:
            # 单个超长 token 只能在字符边界切分，保证仍可渲染。
            if current:
                chunks.append(current)
                current, width = "", 0
            for char in token:
                size = 2 if _is_wide(char) else 1
                if current and (width + size > max_width or len(current) + 1 > max_chars):
                    chunks.append(current)
                    current, width = "", 0
                current += char
                width += size
            continue
        if current and (width + token_width > max_width or len(current) + len(token) > max_chars):
            chunks.append(current)
            current, width = "", 0
        current += token
        width += token_width
    if current:
        chunks.append(current)
    return chunks


def display_lifeline(lifeline) -> str:
    """业务标签与源码身份：单行放得下就用单行，否则按显示宽度折行。"""
    name = str(lifeline.get("name") or "").strip()
    label = str(lifeline.get("label") or "").strip()
    if not label:
        return "<br/>".join(_wrap_identity(name, _LIFELINE_LINE_WIDTH, _LIFELINE_LINE_WIDTH))
    if _display_width(label) + _display_width(name) + 2 <= _LIFELINE_SINGLE_LINE:
        return f"{label}（{name}）"
    wrapped = (_wrap_identity(label, _LIFELINE_LABEL_CHARS, _LIFELINE_LINE_WIDTH)
               + _wrap_identity(name, _LIFELINE_LINE_WIDTH, _LIFELINE_LINE_WIDTH))
    return "<br/>".join(wrapped)


def business_diagram(flow, diagram) -> str:
    """按生命线身份重写参与者显示名；证据注释与其他结构行原样保留。"""
    identities = {str(item.get("alias") or "").strip(): item for item in flow.get("lifelines") or []}
    # 生成侧先消除同一 alias 的重复嵌套与无边界碎片窗口，再做折行和布局。
    diagram = normalize_business_activations(diagram)
    lines = []
    for line in str(diagram).replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        match = _DECLARATION_RE.match(line)
        lifeline = identities.get(match[3]) if match else None
        display = display_lifeline(lifeline) if lifeline else ""
        if match and display:
            lines.append(f"{match[1]}{match[2]} {match[3]} as {display}")
        elif line.strip() in _BARE_ARM_KEYWORDS:
            # 无标签控制臂在 Mermaid 中合法，确定性渲染子集要求可校验的标签。
            lines.append(f"{line} 其他条件")
        else:
            lines.append(line)
    rendered = wrap_sequence_labels("\n".join(lines), participants=False)
    rendered = ensure_sequence_layout(rendered)
    # 顶部预激活在 Mermaid 中紧贴参与者框底；用原生透明背景层留出安全间距。
    return add_preactivation_headroom(rendered).strip("\n")


def _business_cell(value) -> str:
    """GFM 单元格：换行转 <br/>，竖线转义，避免打断表体。"""
    return str(value).replace("\r", " ").replace("\n", "<br/>").replace("|", "\\|")


def business_rows(rows) -> list:
    """阅读层表格只接受业务分支行；技术守卫行保留在分析层参与对账。"""
    return [row for row in rows or [] if str(row.get("visibility") or "business") == "business"]


def _business_matrix(rows) -> list[str]:
    lines = ["| 业务条件 | 执行行为 | 业务结果 |", "| --- | --- | --- |"]
    for row in rows:
        evidence = " ".join(f"<!-- evidence:{ref} -->" for ref in row.get("evidence_refs") or [])
        lines.append("| {condition} | {behavior} | {result} {evidence} |".format(
            condition=_business_cell(row["condition"]), behavior=_business_cell(row["behavior"]),
            result=_business_cell(row["result"]), evidence=evidence).rstrip())
    return lines


def _render_business_entry(facts, analysis) -> str:
    """阅读层文档：业务总览加子流程，证据留在结构与注释里。"""
    flow = analysis["business_flow"]
    review = analysis["review"]
    presentation = flow.get("presentation") or {}
    sections = []
    if presentation:
        sections.append((None, presentation.get("overview") or flow))
        for index, child in enumerate(presentation.get("subflows") or [], start=1):
            sections.append((index, child))
    else:
        sections.append((None, flow))
    lines = [f'<!-- biz-flow-entry: {facts["entry_id"]} -->', f'## {flow["title"]}', "",
             f'入口描述：{review["trigger"]["text"]}', "",
             f'业务功能：{review["purpose"]["text"]}', ""]
    for index, section in sections:
        if index is not None:
            lines += [f"### {index}. {section['title']}", "", str(section["purpose"]), ""]
        rows = business_rows(section.get("matrix") or [])
        lines += ["```mermaid", business_diagram(flow, section.get("diagram") or flow["diagram"]), "```", ""]
        if rows:
            lines += [*_business_matrix(rows), ""]
    lines += ["验证范围：阅读层与已核对源码证据逐步对账；静态可达表示在所列条件下可能执行。", ""]
    return "\n".join(lines)


def _validate_diagrams(rendered: str) -> None:
    """生成阶段只做确定性结构校验；外部渲染器由 check/verify 的渲染门禁负责。"""
    for diagram in re.findall(r"```mermaid\n(.*?)```", rendered, re.S):
        errors = _validate_mermaid(diagram, render=False)
        if errors:
            raise ValueError("MERMAID_INVALID: " + "; ".join(errors))


def render_entry(facts, analysis, *, validate_diagram=True):
    if analysis.get("business_flow"):
        rendered = _render_business_entry(facts, analysis)
        if validate_diagram:
            _validate_diagrams(rendered)
        return rendered
    # annotations 模式只保留事实矩阵，不再生成技术时序图；业务时序图统一
    # 由 business_flow 渲染，避免文档里混入两套图。
    annotations = {a["target_id"]: a for a in analysis["annotations"]}
    label = lambda identifier: _mermaid_text(annotations[identifier]["text"])
    arm_names = {"false": "条件不成立", "true": "条件成立", "rejected": "任务被拒绝", "accepted": "任务已提交",
                 "left_true": "前置条件成立", "left_false": "前置条件不成立"}
    lines = [f'<!-- biz-flow-entry: {facts["entry_id"]} -->',
        f'## {facts["registration"]["business_name"]}', "",
        f'入口描述：{analysis["review"]["trigger"]["text"]}', "",
        f'业务功能：{analysis["review"]["purpose"]["text"]}', "",
        "| 业务行为与结果 | 执行阶段 | 适用条件 |", "| --- | --- | --- |"]
    for array in FACT_ARRAYS:
        for fact in facts[array]:
            conditions = [label(c) if c in annotations else arm_names.get(c, "已提交的后台任务" if c == "submitted" else "异常处理范围" if c.startswith("catch") else "最终清理范围" if c.startswith("finally") else "所列控制条件") for c in fact["conditions"]]
            lines.append(f'<!-- devflow:matrix fact="{fact["fact_id"]}" -->')
            lines.append(f'| {label(fact["fact_id"])} | {"入口处理" if fact["phase"] == "entry" else "后台执行"} | {"，".join(conditions) or "当前声明的正常执行范围"} |')
    lines += ["", f'结果：{analysis["review"]["outcome"]["text"]}', f'失败：{analysis["review"]["failure"]["text"]}', "",
              "验证范围：确定性 Mermaid 子集与冻结事实逐步对账；静态可达表示在所列条件下可能执行。", ""]
    for resolution in analysis.get("resolutions", []):
        locations = "、".join(f"{p['file']}:{p['line']}" for p in resolution["evidence"])
        caption = "非业务决策行" if resolution["classification"] == "non_business_decision" else "误判说明" if resolution["classification"] == "non_persistence" else "正常完成说明"
        lines += [f"{caption}：{resolution['explanation']}（证据 `{locations}`；`{resolution['finding']}`）。", ""]
    return "\n".join(lines)


def render_module(module, entries, git, scan, *, facts, analyses, module_meta, comparison="business_changed"):
    return "\n".join([f"<!-- biz-flow-module: {module} -->",
        f'<!-- devflow:flow-source-fingerprint value="{scan.source_fingerprint}" -->',
        f'# {module_meta["display_name"]}', "",
        *[render_entry(facts[e.entry_id], analyses[e.entry_id]) for e in entries]]).rstrip() + "\n"


def _split_entry_ids(raw: str) -> list[str]:
    """拆分入口列表，保留方法参数中的逗号。"""
    parts, start, depth = [], 0, 0
    for index, char in enumerate(raw):
        if char == "(":
            depth += 1
        elif char == ")" and depth:
            depth -= 1
        elif char == "," and not depth:
            if value := raw[start:index].strip():
                parts.append(value)
            start = index + 1
    if value := raw[start:].strip():
        parts.append(value)
    return parts


def _slug(value: str) -> str:
    # Keep the source comment's words, including CJK, in the stable filename.
    return re.sub(r"[^\w-]+", "-", value.strip().lower(), flags=re.UNICODE).strip("-_") or "module"


_CJK_RE = re.compile(r"[\u3400-\u9fff]")


def _chinese_module_filename(index: int, name: str) -> str:
    """文件名主体使用一句业务短语，仅保留中文、字母和数字。"""
    label = re.sub(r"[^A-Za-z0-9\u3400-\u9fff]", "", _display(str(name)))
    return f"{index:02d}-{label}.md"


def _is_chinese_module_filename(value: object) -> bool:
    raw = str(value or "").replace("\\", "/")
    return bool(
        re.fullmatch(r"\d{2}-[A-Za-z0-9\u3400-\u9fff]+\.md", raw)
        and _CJK_RE.search(raw)
        and ".." not in Path(raw).parts
    )


def _module_function_summary(name: str, entries: list[EntryPoint]) -> str:
    """Use the source or user label verbatim, without a business vocabulary."""
    return _display(name)


def _module_business_description(entries: list[EntryPoint], candidates: list[EntryPoint]) -> str:
    """Keep source descriptions and labels; ownership remains user controlled."""
    included = {entry.entry_id for entry in entries}
    partial = any(entry.entry_id not in included and any(
        (entry.file, entry.module_label) == (owned.file, owned.module_label) for owned in entries)
        for entry in candidates)
    labels = []
    for entry in entries:
        description = entry.module_description.strip()
        subject = entry.module_label.strip()
        # 模块名加控制器仅说明实现层，入口摘要能说明已有业务动作。
        controller_caption = bool(subject) and description.rstrip("。.") in {
            subject + "控制器", subject + " 控制器", subject + "管理控制器", subject + " 管理控制器",
        }
        labels.append(entry.business_name if partial or controller_caption else description or entry.business_name)
    descriptions = list(dict.fromkeys(label for label in labels if label))
    for index in range(len(descriptions) - 1):
        descriptions[index] = descriptions[index].rstrip("。；; ")
    return "；".join(descriptions)


def _mermaid_text(value: object, limit: int = 140) -> str:
    """Make arbitrary evidence safe for Mermaid sequence labels."""
    text = str(redact(value)).replace("\r", " ").replace("\n", " ")
    text = re.sub(r"\s+", " ", text).replace(";", "；").replace("|", "／").strip()
    return text[:limit]


def _display(value: str) -> str:
    """Preserve source/user labels without a project vocabulary."""
    value = str(value).strip()
    return value if _CJK_RE.search(value) else f"业务模块（{value}）"


def exclusion_categories(exclusions: list[dict]) -> list[tuple[str, int, str]]:
    """按排除语义分类展示；完整入口和源码证据仍由总览保存。"""
    groups: dict[str, int] = {}
    reasons = {
        "测试及契约校验": "测试、契约声明不属于运行时业务入口。",
        "客户端与外部调用契约": "出站调用属于协作依赖，不是服务端接收入口。",
        "仓储及数据访问": "保留调用链中的数据操作，不作为独立入口。",
        "基础设施配置及日志": "配置和辅助日志不直接产生业务结果。",
        "文件处理辅助方法": "被业务调用，没有独立文件触发注册。",
        "框架管理及静态资源": "健康检查、指标、管理和静态资源不承载业务处理。",
        "其他已证明的非业务候选": "按逐项源码证据排除，明细保留在总览。",
    }
    for item in exclusions:
        reason = str(item.get("reason", ""))
        if re.search(r"测试|SDK|契约声明", reason):
            category = "测试及契约校验"
        elif re.search(r"Feign|出站|客户端", reason):
            category = "客户端与外部调用契约"
        elif re.search(r"DAO|仓储|数据访问|持久化适配器", reason):
            category = "仓储及数据访问"
        elif re.search(r"配置|日志", reason):
            category = "基础设施配置及日志"
        elif "文件" in reason:
            category = "文件处理辅助方法"
        elif re.search(r"健康|框架管理|静态资源", reason):
            category = "框架管理及静态资源"
        else:
            category = "其他已证明的非业务候选"
        groups[category] = groups.get(category, 0) + 1
    return [(category, groups[category], reason) for category, reason in reasons.items() if category in groups]






def _non_business_reason(entry: EntryPoint) -> str | None:
    """Suggest exclusions while keeping every candidate in the scan evidence."""
    identifier = entry.identifier.casefold()
    relative = entry.file.replace("\\", "/").casefold()
    filename = Path(relative).stem
    parts = set(Path(relative).parts)
    if re.search(r"(?:^|[/ ])(?:health|actuator|metrics|static|swagger|openapi)(?:[/ ]|$)", identifier):
        return "健康检查、框架管理或静态资源入口，不承载业务处理。"
    if {"test", "tests", "src/test", "src/tests"} & parts or re.search(r"(?:test|tests|it|architecturetest)$", filename):
        return "测试或架构校验入口，不是运行时业务触发器。"
    if re.search(r"(?:^|[/])(?:config|configuration|settings|bootstrap)(?:[/]|$)", relative) or re.search(r"(?:config|configuration|settings)$", filename):
        return "基础设施配置入口，不直接产生业务结果。"
    if re.search(r"(?:dao|repository|persistence|persistenceadapter|dataaccess)$", filename) or re.search(r"(?:^|[/])(?:dao|repository|persistence|infrastructure)(?:[/]|$)", relative):
        return "DAO、仓储或基础设施适配器是被调用的数据访问实现，不是独立业务触发器。"
    return None


def _non_business_candidate(entry: EntryPoint) -> bool:
    return _non_business_reason(entry) is not None


def module_overview(mapping: dict) -> list[str]:
    """对话与持久化总览共用三列表格，显示文件名主体而非扩展名。"""
    excluded_ids = {item["candidate"] for item in mapping.get("exclusions", [])}
    lines = ["| 业务模块文件名 | 业务描述 | 入口数量 |", "| --- | --- | ---: |"]
    for module in sorted(mapping.get("modules", []), key=lambda item: item["name"]):
        filename = str(redact(Path(str(module["file"])).stem))
        description = str(redact(module["responsibility"])).replace("|", "\\|").replace("\n", " ")
        count = len(set(module["entry_ids"]) - excluded_ids)
        lines.append(f"| {filename} | {description} | {count} |")
    return lines


def registration_overview(scan: ScanResult) -> list[str]:
    """注册候选审计与业务入口清单分别对账，未支持注册不能静默丢弃。"""
    groups = {}
    for item in scan.registration_audit:
        counts = groups.setdefault(str(item["adapter"]), {"registered": 0, "business": set(), "excluded": set(), "unresolved": 0})
        counts["registered"] += 1
        status = item["status"]
        if status in {"business", "excluded"}:
            counts[status].update(item.get("entry_ids", []))
        else:
            counts["unresolved"] += 1
    lines = ["## 注册覆盖审计", "", "| 注册类型 | 注册候选 | 业务入口 | 排除入口 | 未解析注册 |",
             "| --- | ---: | ---: | ---: | ---: |"]
    for adapter, counts in sorted(groups.items()):
        lines.append(f"| {adapter} | {counts['registered']} | {len(counts['business'])} | {len(counts['excluded'])} | {counts['unresolved']} |")
    lines.extend(["", "覆盖边界：审计已支持的静态注册；动态注册及未支持的声明必须保留未决，不能据此推断不存在其他业务入口。", ""])
    if scan.coverage_gaps:
        lines.extend(["## 注册覆盖缺口", "", *[
            f"- `{item['file']}:{item['line']}`：{item['reason']}；补充静态注册证据或扩展包内适配器后重新 discover。"
            for item in scan.coverage_gaps], ""])
    return lines


def readable_inventory(scan: ScanResult, mapping: dict) -> list[str]:
    """Render the same complete, evidence-backed inventory at every CLI stage."""
    entries = {entry.entry_id: entry for entry in (scan.all_entries or scan.entries)}
    modules = sorted(mapping.get("modules", []), key=lambda item: item["name"])
    exclusions = {item["candidate"]: item for item in mapping.get("exclusions", [])}
    owners = {entry_id: module["name"] for module in modules for entry_id in module["entry_ids"]}
    groups = {
        module["name"]: sorted(
            entry_id for entry_id, entry in entries.items()
            if owners.get(entry_id) == module["name"]
            or (entry_id in exclusions and exclusions[entry_id].get("module", entry.module) == module["name"])
        )
        for module in modules
    }

    def clean(value: object) -> str:
        return str(redact(value or "")).replace("|", "\\|").replace("\n", " ").strip()

    def entry_row(entry_id: str) -> str:
        entry = entries[entry_id]
        exclusion = exclusions.get(entry_id)
        evidence = "; ".join(
            f"{item.get('file', entry.file)}:{item.get('line', entry.line)}"
            for item in entry.source_evidence if isinstance(item, dict)
        )
        evidence = evidence or f"{entry.file}:{entry.line}"
        status = "excluded" if exclusion else entry.scope_status
        reason = exclusion["reason"] if exclusion else (entry.exclusion_reason or "")
        return (
            f"| {clean(entry.business_name or '待确认')} | {clean(entry.trigger_summary)} | `{clean(entry_id)}` | "
            f"`{clean(evidence)}` | {status} | {clean(reason)} |"
        )

    lines = ["<!-- devflow:inventory -->", "## 业务模块划分", "", *module_overview(mapping)]
    lines.extend(["", *registration_overview(scan)])
    lines.extend(["", "## 建议忽略的入口", "", "| 类别 | 数量 | 原因 |", "| --- | ---: | --- |"])
    for category, count, reason in exclusion_categories(list(exclusions.values())):
        lines.append(f"| {category} | {count} | {reason} |")
    lines.extend(["", '<details id="排除明细">', "<summary>展开忽略项明细与源码证据</summary>", "",
                  "| 入口 ID | 源码位置 | 建议 | 原因 |", "| --- | --- | --- | --- |"])
    for entry_id, item in sorted(exclusions.items()):
        lines.append(f"| `{clean(entry_id)}` | `{clean('; '.join(item['evidence']))}` | 排除 | {clean(item['reason'])} |")
    if not exclusions:
        lines.append("| — | — | 保留 | 未发现建议忽略项。 |")
    lines.extend(["", "</details>"])
    lines.extend(["", "## 完整入口清单", ""])
    rendered = set()
    for module in modules:
        ids = groups[module["name"]]
        lines.extend([f'<details id="{_slug(module["name"])}-入口">',
                      f"<summary>{clean(module['display_name'])}入口（{len(ids)} 个）</summary>", "",
                      "| 业务名称 | 触发方式 | 入口 ID | 源码位置 | 范围状态 | 排除原因 |",
                      "| --- | --- | --- | --- | --- | --- |", *[entry_row(entry_id) for entry_id in ids],
                      "", "</details>", ""])
        rendered.update(ids)
    remaining = sorted(set(entries) - rendered)
    if remaining:
        lines.extend(['<details id="技术候选入口">', f"<summary>技术候选入口（{len(remaining)} 个）</summary>", "",
                      "| 业务名称 | 触发方式 | 入口 ID | 源码位置 | 范围状态 | 排除原因 |",
                      "| --- | --- | --- | --- | --- | --- |", *[entry_row(entry_id) for entry_id in remaining],
                      "", "</details>", ""])
    unresolved = [entry for entry in entries.values() if entry.entry_id not in exclusions and entry.business_name in {"", "待确认"}]
    if unresolved:
        lines.extend(["## 待确认名称", "", *[
            f"- `{clean(entry.entry_id)}`：入口适配器未提供可确认的中文行为名称；请补齐触发、处理器或注册证据。"
            for entry in unresolved
        ], ""])
    if scan.unresolved:
        lines.extend(["## 待源码复核", "", "静态未解析记录应先由只读入口代理补证；不是要求用户逐条解答的业务问题。", "",
                      "<details>", f"<summary>展开 {len(scan.unresolved)} 项待复核证据</summary>", "",
                      *[f"- {clean(finding)}" for finding in scan.unresolved], "", "</details>", ""])
    lines.append("<!-- /devflow:inventory -->")
    return lines


def analysis_status_overview(scan, mapping, docs_root, completed=()):
    lines = ["<!-- devflow:analysis-status -->", "## 模块分析状态", "",
             "| 模块文件 | 流程分析状态 |", "| --- | --- |"]
    for module in sorted(mapping["modules"], key=lambda item: item["name"]):
        path = docs_root / module["file"]
        text = path.read_text(encoding="utf-8") if path.is_file() else ""
        fingerprint = re.search(r'<!-- devflow:flow-source-fingerprint value="([^"]+)" -->', text)
        status = "已完成" if module["file"] in completed or fingerprint and fingerprint[1] == scan.source_fingerprint else (
            "源码已变更，原流程待重新分析" if "```mermaid" in text else "待分析")
        filename = str(redact(module["file"]))
        lines.append(f"| [{Path(filename).stem}]({filename}) | {status} |")
    return "\n".join([*lines, "", "<!-- /devflow:analysis-status -->"])


def validate_inventory(scan, markdown, mapping):
    block = re.search(r"(?s)<!-- devflow:inventory -->\n(.*?)\n<!-- /devflow:inventory -->", markdown)
    expected = "\n".join(readable_inventory(scan, mapping)[1:-1])
    return [] if block and block[1] == expected else ["总览业务范围及入口清单与注册证据或模块归属不一致"]


def _validate_mermaid(diagram: str, *, render=True) -> list[str]:
    """Validate the sequence subset emitted by this skill before claiming it renders."""
    renderer = (shutil.which("mmdc.cmd") or shutil.which("mmdc")) if render else None
    renderer_path = Path(renderer) if renderer else None
    signature = str(renderer_path.resolve()) + str(renderer_path.stat().st_mtime_ns) if renderer_path and renderer_path.is_file() else str(renderer) + ":" + str(id(subprocess.run))
    cache_key = hashlib.sha256((signature + "\0" + diagram.replace("\r\n", "\n").replace("\r", "\n")).encode("utf-8")).hexdigest()
    cached = _MERMAID_CACHE.get(cache_key)
    if cached is not None:
        return list(cached)
    if ";" in diagram:
        return ["ASCII semicolon is not allowed in Mermaid sequence labels"]
    lines = [line.strip() for line in diagram.splitlines() if line.strip()]
    if lines and lines[0].startswith("%%{init:"):
        lines = lines[1:]
    if not lines or lines[0] != "sequenceDiagram":
        return ["missing sequenceDiagram header"]
    if "autonumber" not in lines[1:]:
        return ["missing autonumber"]
    errors = validate_sequence(diagram)
    if errors or not renderer:
        return errors
    cache_path = state_root() / "biz-flow" / "render-cache" / (cache_key + ".json")
    if renderer_path.is_file() and cache_path.is_file():
        try:
            if json.loads(cache_path.read_text(encoding="utf-8")) == {"diagram_hash": cache_key, "passed": True}:
                _MERMAID_CACHE[cache_key] = ()
                return []
        except (ValueError, OSError):
            pass
    # Use Mermaid's own parser when the optional CLI is installed. The custom
    # validator above remains the deterministic fallback for normal installs.
    try:
        timeout = float(os.environ.get("DEVFLOW_MERMAID_TIMEOUT", "180"))
        if not 0 < timeout < float("inf"):
            raise ValueError("DEVFLOW_MERMAID_TIMEOUT must be a finite positive number of seconds")
        with tempfile.TemporaryDirectory(prefix="biz-flow-mermaid-") as temporary:
            source = Path(temporary) / "diagram.mmd"
            output = Path(temporary) / "diagram.svg"
            source.write_text(diagram, encoding="utf-8")
            completed = subprocess.run(
                [renderer, "-i", str(source), "-o", str(output), "-q"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )
            if completed.returncode:
                detail = (completed.stderr or completed.stdout or "Mermaid renderer failed").strip()
                errors = [f"Mermaid renderer rejected diagram: {detail[:240]}"]
                return errors
            svg = ET.parse(output).getroot()
            if svg.tag != "{http://www.w3.org/2000/svg}svg":
                errors = ["Mermaid renderer did not produce an SVG document"]
                return errors
            geometry = {"x", "y", "x1", "x2", "y1", "y2", "cx", "cy", "r", "rx", "ry", "dx", "dy",
                        "width", "height", "viewBox", "points", "d", "transform"}
            if any(re.search(r"(?<!\w)(?:NaN|[+-]?Inf(?:inity)?|undefined)(?!\w)", value, re.I)
                   for element in svg.iter() for key, value in element.attrib.items() if key in geometry):
                errors = ["Mermaid renderer produced non-finite SVG coordinates"]
                return errors
    except ET.ParseError as exc:
        errors = [f"Mermaid renderer produced invalid SVG: {exc}"]
        return errors
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        errors = [f"Mermaid renderer unavailable: {exc}"]
        return errors
    if renderer_path.is_file():
        write_json(cache_path, {"diagram_hash": cache_key, "passed": True})
        trim_cache(cache_path.parent)
    _MERMAID_CACHE[cache_key] = tuple(errors)
    return errors


def write_entry_directory(scan: ScanResult, docs_root: Path, mapping: dict) -> list[str]:
    """总览拥有完整清单；模块仅保留标题及已有流程内容。"""
    candidates = {entry.entry_id: entry for entry in (scan.all_entries or scan.entries)}
    excluded = {item["candidate"] for item in mapping.get("exclusions", [])}
    assigned = [entry_id for module in mapping.get("modules", []) for entry_id in module["entry_ids"]]
    errors = []
    if len(assigned) != len(set(assigned)):
        errors.append("入口目录存在重复归属")
    if set(assigned) != set(candidates) - excluded:
        errors.append("入口目录未完整覆盖业务入口")
    for module in mapping.get("modules", []):
        if not _is_chinese_module_filename(module["file"]):
            errors.append(f"模块文件名不符合业务命名要求：{module['file']}")
    if errors:
        return errors
    current_files = {module["file"] for module in mapping.get("modules", [])}
    for path in docs_root.glob("*.md"):
        if path.name in current_files:
            continue
        text = path.read_text(encoding="utf-8")
        # 归组变更只清理完整的自动清单骨架，已有流程或人工补充必须保留。
        if re.fullmatch(r"(?s)<!-- biz-flow-module: [^\n]+ -->\n# [^\n]+\n\s*(?:<!-- devflow:entry-directory -->.*?<!-- /devflow:entry-directory -->\s*)?", text):
            path.unlink()
    for module in mapping.get("modules", []):
        path = docs_root / module["file"]
        text = path.read_text(encoding="utf-8") if path.is_file() else ""
        if "<!-- devflow:entry-directory -->" in text:
            text = re.sub(r"(?s)<!-- devflow:entry-directory -->.*?<!-- /devflow:entry-directory -->\n?", "", text)
        if not text:
            text = f"<!-- biz-flow-module: {module['name']} -->\n# {module['display_name']}\n"
        if not path.is_file() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8")
    return []
