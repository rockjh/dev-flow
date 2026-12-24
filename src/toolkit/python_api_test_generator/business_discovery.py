"""在已冻结资料中定位尚未提取的入口，供业务包负责人查证。"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from .design_rules import _BIZ_ENTRY_RE, build_rules, understanding_errors
from ..core.redaction import redact
from . import baseline as base
from .api_generation import _relativize_design
from .business_packages import GroupingError, _accepted_sources, _operation, _relative, group_endpoints


def protocol_binding(manifest, endpoint):
    source = manifest["source"]
    method, path = endpoint["method"].upper(), endpoint["path"]
    pointer_path = path.replace("~", "~0").replace("/", "~1")
    file = source["file"]
    if file.startswith("contracts/"):
        file = "qa/openapi/" + file.removeprefix("contracts/")
    return {"file": file,
            "sha256": source.get("input_sha256") or source["sha256"],
            "pointer": f"/paths/{pointer_path}/{method.lower()}", "method": method, "path": path,
            "endpoint_id": endpoint["id"], "obligation_ids": sorted({row["id"] for row in endpoint.get("obligations", [])})}


def _materials(snapshot, designs):
    materials = {}
    for path in designs:
        path = Path(path)
        if not path.is_relative_to(snapshot) or not _relative(path.relative_to(snapshot).as_posix()):
            raise ValueError("业务设计必须位于本次冻结输入内")
        name = path.relative_to(snapshot).as_posix()
        if path in materials:
            raise ValueError(f"冻结业务设计路径重复：{name}")
        materials[path] = base._regular(snapshot, name).read_bytes()
    if not materials:
        raise ValueError("缺少已验收的业务设计资料，请核对验收及生成范围")
    return materials


def _entry_sections(text, entry_ids):
    markers = list(_BIZ_ENTRY_RE.finditer(text))
    if not markers:
        return []
    return [(text.count("\n", 0, item.start()) + 2,
             text.count("\n", 0, markers[index + 1].start()) + 1 if index + 1 < len(markers) else None)
            for index, item in enumerate(markers) if item[1].strip() in entry_ids]


def _content_lines(text, sections):
    return {number: line for number, line in enumerate(text.split("\n"), 1)
            if line.strip() and not line.lstrip().startswith(("#", "<!--", "```"))
            and any(start <= number and (end is None or number < end) for start, end in sections)}


def _entry_ids(module):
    ids = module.get("entry_ids", [])
    if (not isinstance(ids, list) or any(not isinstance(item, str) or not item.strip() for item in ids)
            or len(set(ids)) != len(ids)):
        raise ValueError(f"验收模块入口清单无效：{module['file']}")
    return ids


def _registrations(accepted, manifest, missing):
    operations = {_operation(endpoint): endpoint["id"] for endpoint in manifest["endpoints"]}
    registered = {}
    for file, module in accepted.items():
        entries = _entry_ids(module)
        http = {}
        for entry in entries:
            kind, _, registration = entry.partition(":")
            if kind not in {"url", "webhook", "sse"}:
                continue
            matches = [operations[registration]] if registration in operations else [
                eid for operation, eid in operations.items() if registration.startswith(operation + ":")
            ]
            if len(matches) > 1 and missing.keys() & set(matches):
                raise ValueError(f"验收入口在当前协议中存在多个归属候选：{file}，请核对 HTTP 路径及入口绑定")
            http[entry] = matches[0] if len(matches) == 1 else None
        registered[file] = (entries, http)
    return registered


def _raw_locations(scope, registrations, texts, documents, missing):
    automatic, raw = {}, defaultdict(dict)
    for endpoint in scope["endpoints"]:
        eid, operation = endpoint["id"], _operation(endpoint)
        if eid not in missing:
            continue
        owners = {}
        for file, (ids, http) in registrations.items():
            matches = [entry for entry, registered_eid in http.items() if registered_eid == eid]
            if matches:
                owners[file] = matches
            if len(matches) > 1:
                raise ValueError(f"{operation} 在验收模块 {file} 中的入口绑定不唯一")
            if not matches and (http or documents[file]["understanding"] != "unknown"):
                continue
            text = texts[file]
            sections = _entry_sections(text, matches)
            if not _BIZ_ENTRY_RE.search(text):
                sections = [(1, None)]
            lines = _content_lines(text, sections)
            if lines:
                raw[eid][file] = lines
                if matches and (len(ids) == 1 or _BIZ_ENTRY_RE.search(text)):
                    automatic[eid] = {(file, min(lines))}
        if len(owners) > 1:
            raise ValueError(f"{operation} 的验收模块归属冲突：{', '.join(sorted(owners))}，请先核对上游归属")
        if owners:
            # 验收已绑定的入口只能从同一模块取原文。
            raw[eid] = {file: lines for file, lines in raw[eid].items() if file in owners}
    return automatic, raw


def _review_plan(mapping, previous, raw, digests):
    reviewed = defaultdict(set)
    fields = {"endpoint_id", "file", "line", "sha256"}

    def verify(row, *, submitted):
        if not isinstance(row, dict) or "endpoint_id" not in row:
            return row
        expected = fields | {"quote"} if submitted else fields
        if (set(row) != expected or not isinstance(row.get("endpoint_id"), str)
                or not _relative(row.get("file")) or type(row.get("line")) is not int):
            if submitted:
                raise ValueError("原文归属证据需要 endpoint_id、相对路径 file、line、quote 和文档 sha256")
            return row
        eid, file, line = row["endpoint_id"], row["file"], row["line"]
        quote = row.get("quote")
        content = raw.get(eid, {}).get(file, {}).get(line)
        if (content is None or row["sha256"] != digests.get(file)
                or (submitted and (not isinstance(quote, str) or not quote.strip() or quote not in content
                                   or redact(quote) != quote))):
            if submitted:
                raise ValueError(f"原文归属证据不属于所选入口或与冻结摘要不符：{file}:{line}")
            return row
        reviewed[eid].add((file, line))
        return {key: row[key] for key in row if key != "quote"}

    for module in (previous or {}).get("modules", {}).values():
        if module.get("ownership") == "business_plan":
            for row in module.get("evidence") or []:
                if isinstance(row, dict) and row.get("endpoint_id") in module.get("endpoints", {}):
                    verify(row, submitted=False)
    if isinstance(mapping, dict) and isinstance(mapping.get("modules"), list):
        mapping = {**mapping, "modules": [
            {**module, "evidence": [verify(row, submitted=True) for row in module["evidence"]]}
            if isinstance(module, dict) and isinstance(module.get("evidence"), list) else module
            for module in mapping["modules"]
        ]}
    return mapping, reviewed


def discover(manifest, snapshot, designs, approved, accepted_modules, mapping, previous):
    """保留现有规则和归属门禁，仅开放具备验收来源的提取缺口。"""
    snapshot = Path(snapshot).resolve()
    materials = _materials(snapshot, designs)
    approved = tuple(approved)
    endpoints = manifest["endpoints"]
    if len({_operation(endpoint) for endpoint in endpoints}) != len(endpoints):
        raise ValueError("OpenAPI HTTP 操作冲突，无法唯一确定排除和归属")
    rules, diagnostics = build_rules(snapshot, materials, manifest, approved_exclusions=approved)
    # 用映射清单识别旧提取器的诊断，不按业务正文推断缺口。
    missing = {item["endpoint_id"]: item["openapi_operation"] for item in rules.get("mapping", {}).get("items", [])
               if item["category"] == "openapi_without_design"}
    extraction_gaps = {f"missing design documentation for OpenAPI endpoint {operation}" for operation in missing.values()}
    blockers = [message for message in diagnostics if message not in extraction_gaps]
    if not blockers and extraction_gaps:
        rules["understanding_status"] = "complete"
    blockers.extend(understanding_errors(rules))
    if blockers:
        raise ValueError("；".join(blockers).replace(str(snapshot), "<source>"))

    rules = _relativize_design(rules, snapshot)
    if accepted_modules:
        rules["accepted_modules"] = list(accepted_modules)
    excluded = {_operation(row) for row in approved}
    scope = {**manifest, "endpoints": [row for row in endpoints if _operation(row) not in excluded]}
    if not missing:
        return rules, group_endpoints(scope, rules, mapping=mapping, previous=previous)

    source_bytes = {path.relative_to(snapshot).as_posix(): data for path, data in materials.items()}
    documents = {doc["path"]: doc for doc in rules["documents"]}
    accepted = _accepted_sources(rules) or {}
    texts, digests = {}, {}
    for name in accepted:
        document = documents[name]
        data = source_bytes[name]
        if document["sha256"] != base._hash(data):
            raise ValueError(f"原始设计内容与提取结果的冻结摘要不一致：{name}")
        texts[name] = data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
        digests[name] = document["sha256"]
    registrations = _registrations(accepted, manifest, missing)
    entry_refs, raw = _raw_locations(scope, registrations, texts, documents, missing)
    mapping, reviewed = _review_plan(mapping, previous, raw, digests)
    gaps = {}
    for row in scope["endpoints"]:
        eid = row["id"]
        if eid not in missing:
            continue
        locations = [{"file": file, "line": min(lines), "sha256": digests[file]}
                     for file, lines in sorted(raw.get(eid, {}).items())]
        gaps[eid] = {"id": f"{eid}_DESIGN_REVIEW", "protocol": protocol_binding(manifest, row),
                     "design_sources": locations,
                     "reason": "已验收原文未提取结构化分支，请核对协议、设计和固定提交源码"}
    absent = [gap["protocol"]["method"] + " " + gap["protocol"]["path"] for gap in gaps.values()
              if not gap["design_sources"]]
    if absent:
        raise ValueError(f"缺少可核对的已验收设计原文：{', '.join(absent)}，请核对验收文档、入口和选择范围")

    partition = group_endpoints(scope, rules, mapping=mapping, previous=previous, entry_refs=entry_refs,
                                reviewed=reviewed, review_candidates=gaps)
    metadata, groups = partition
    for name, endpoints in groups.items():
        for row in endpoints:
            eid = row["id"]
            if eid not in gaps:
                continue
            owned = entry_refs.get(eid, set()) | reviewed.get(eid, set())
            if not owned:
                raise GroupingError(f"{_operation(row)} 需提交已核对的原文归属，Tag 映射无法完成查证", [gaps[eid]])
            # 明确归属后仅把实际绑定的原文交给包负责人。
            evidence = {(item["file"], item["line"]) for item in metadata[name]["evidence"]
                        if item.get("endpoint_id", eid) == eid}
            bound = owned & evidence
            if not bound:
                raise ValueError(f"{_operation(row)} 缺少当前业务包的原文归属证据")
            gaps[eid]["design_sources"] = [{"file": file, "line": line, "sha256": digests[file]}
                                            for file, line in sorted(bound)]
    rules["discovery_gaps"] = gaps
    return rules, partition
