"""用已绑定的设计证据确定 Python API 端点的唯一业务归属。"""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import PurePosixPath

from .parse_openapi import canonical_fingerprint, partition_manifest
from ..core.redaction import redact
from .api_render import _snake, package_id


class GroupingError(ValueError):
    """归属未确定时，将端点和可用引用交给 Agent 继续分析。"""

    def __init__(self, message, candidates):
        super().__init__(message)
        self.candidates = candidates


def _package(value):
    if not isinstance(value, str) or len(value) > 128:
        raise ValueError(f"业务包 ID 必须为可移植的 Python 包名：{value!r}")
    return package_id(value)


def _relative(value):
    if not isinstance(value, str) or not value or not value.isprintable() or re.search(r"[\\:]", value):
        return None
    path = PurePosixPath(value)
    if path.parts and not path.is_absolute() and ".." not in path.parts and path.as_posix() == value:
        return path
    return None


def _operation(endpoint):
    return f"{endpoint['method'].upper()} {endpoint['path']}"


def _list(value, field):
    if not isinstance(value, list):
        raise ValueError(f"{field} 必须为列表")
    return value


def _display(value):
    if (not isinstance(value, str) or not value.strip() or not value.isprintable()
            or redact(value) != value):
        raise ValueError("业务包 name 必须为可展示的业务名称")
    return value.strip()


def _locations(refs):
    return [{"file": file, "line": line} for file, line in sorted(refs)]


def _design_refs(rules, endpoint_ids):
    refs = defaultdict(set)
    for rule in rules.get("rules", []):
        endpoint_id = rule.get("endpoint_id")
        source = rule.get("evidence", {})
        file = source.get("file")
        if endpoint_id in endpoint_ids and source.get("source_kind") == "design" and _relative(file):
            for line in (source.get("line"), rule.get("section_line")):
                if type(line) is int and line > 0:
                    refs[endpoint_id].add((file, line))
    return refs


def _accepted_sources(rules):
    if "accepted_modules" not in rules:
        return None
    sources = {}
    documents = {doc["path"] for doc in rules.get("documents", []) if _relative(doc.get("path"))}
    for module in _list(rules["accepted_modules"], "accepted_modules"):
        file = _relative(module.get("file")) if isinstance(module, dict) else None
        if file is None:
            raise ValueError("验收模块缺少有效的相对文档路径")
        # 验收清单的路径相对于业务文档根，规则则以冻结输入根为基准。
        matches = ([file.as_posix()] if file.as_posix() in documents else
                   sorted(path for path in documents if path.endswith("/" + file.as_posix())))
        if len(matches) > 1 or any(path in sources for path in matches):
            raise ValueError(f"验收模块文档的归属冲突：{file.as_posix()}")
        if matches:
            sources[matches[0]] = module
    return sources


def _old_owners(previous):
    owners = {}
    modules = previous.get("modules", {}) if previous is not None else {}
    if not isinstance(modules, dict):
        raise ValueError("历史业务包缺少模块索引")
    for module_id, module in modules.items():
        key = _package(module_id)
        for endpoint_id in module.get("endpoints", {}):
            if endpoint_id in owners:
                raise ValueError(f"历史端点归属冲突：{endpoint_id}")
            owners[endpoint_id] = key
    return owners


_PLAN_FIELDS = {"endpoint_ids", "operations", "evidence"}
_LEGACY_FIELDS = {"swagger_tags", "operation_ids", "path_prefixes", "default"}


def _ownership_fingerprint(ids, evidence, by_id, documents, locations):
    digests = {file: documents.get(file) for file, _ in evidence}
    if not all(isinstance(digest, str) and digest for digest in digests.values()):
        return None
    return canonical_fingerprint([[(eid, _operation(by_id[eid])) for eid in sorted(ids)],
                                   locations, digests])


def _explicit_groups(entries, by_id, refs, documents, reviewed):
    profiles, claims = {}, {}
    operations = {_operation(endpoint): eid for eid, endpoint in by_id.items()}
    for entry in entries:
        if _LEGACY_FIELDS & entry.keys():
            raise ValueError("业务方案与旧 Tag 模块映射不能混用")
        module_id = _package(entry.get("id"))
        if module_id in profiles:
            raise ValueError(f"业务包 ID 冲突：{module_id}")
        name = _display(entry.get("name"))
        ids = list(_list(entry.get("endpoint_ids", []), f"{module_id}.endpoint_ids"))
        for operation in _list(entry.get("operations", []), f"{module_id}.operations"):
            if not isinstance(operation, str) or operation not in operations:
                raise ValueError(f"{module_id} 的 HTTP 操作不在当前协议：{operation!r}")
            ids.append(operations[operation])
        if not ids or any(not isinstance(eid, str) or eid not in by_id for eid in ids):
            raise ValueError(f"{module_id} 必须声明当前协议中的端点或 HTTP 操作")

        evidence, verified, scoped = set(), defaultdict(set), {}
        for row in _list(entry.get("evidence"), f"{module_id}.evidence"):
            if (not isinstance(row, dict) or not _relative(row.get("file"))
                    or type(row.get("line")) is not int or row["line"] < 1):
                raise ValueError(f"{module_id} 的证据需提供相对路径 file 和正整数 line")
            location = (row["file"], row["line"])
            if set(row) == {"file", "line"}:
                evidence.add(location)
            elif (set(row) == {"endpoint_id", "file", "line", "sha256"} and row["endpoint_id"] in ids
                  and location in reviewed.get(row["endpoint_id"], ()) and row["sha256"] == documents.get(row["file"])):
                verified[row["endpoint_id"]].add(location)
                scoped[(row["endpoint_id"], *location)] = row
            else:
                raise ValueError(f"{module_id} 的原文归属证据未核验或不属于所选操作")
        if not evidence.issubset(set().union(*(refs[eid] for eid in ids))):
            raise ValueError(f"{module_id} 的证据未绑定到所选端点的当前设计")
        for eid in ids:
            if eid in claims:
                raise ValueError(f"{_operation(by_id[eid])} 的主归属冲突：{claims[eid]}、{module_id}")
            if not (refs[eid] & evidence or verified[eid]):
                raise ValueError(f"{module_id} 缺少 {_operation(by_id[eid])} 的归属证据")
            claims[eid] = module_id
        locations = [*_locations(evidence), *(scoped[key] for key in sorted(scoped))]
        profiles[module_id] = {"name": name, "ownership": "business_plan", "evidence": locations,
                               "ownership_fingerprint": _ownership_fingerprint(
                                   ids, evidence.union(*verified.values()), by_id, documents, locations)}
    return profiles, claims


def _reuse_explicit_groups(previous, by_id, refs, documents, candidates, overrides, assigned, reviewed):
    entries = []
    for module_id, module in sorted((previous or {}).get("modules", {}).items()):
        if module.get("ownership") != "business_plan" or module_id in overrides:
            continue
        ids = set(module.get("endpoints", {}))
        current_ids = ids.intersection(by_id)
        if current_ids.issubset(assigned):
            continue
        if current_ids.intersection(assigned):
            raise GroupingError(f"业务方案仅重新分配了 {module_id} 的部分端点，请补齐其余端点归属", candidates)
        entries.append({"id": module_id, "name": module.get("name"),
                        "endpoint_ids": sorted(ids), "evidence": module.get("evidence")})
    try:
        profiles, claims = _explicit_groups(entries, by_id, refs, documents, reviewed)
    except ValueError as exc:
        raise GroupingError(f"历史业务分组无法复用，请重新提交业务方案：{exc}", candidates) from exc
    for module_id, profile in profiles.items():
        fingerprint = profile["ownership_fingerprint"]
        if not fingerprint or fingerprint != previous["modules"][module_id].get("ownership_fingerprint"):
            raise GroupingError(f"业务包 {module_id} 的历史归属证据已变，请重新提交业务方案", candidates)
    return profiles, claims


def _auto_package(name):
    if isinstance(name, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9]*(?:[ _-]+[A-Za-z0-9]+)*", name):
        try:
            return _package(_snake(name))
        except ValueError:
            pass
    return None


def _file_name(file, endpoints):
    path = PurePosixPath(file)
    name = re.sub(r"^\d+-", "", path.stem)
    if name.casefold() not in {"design", "index", "readme"}:
        return name
    # 通用设计文件只证明分组边界，使用语义目录名或组内唯一的资源名称补足命名。
    directory = path.parent.name
    if directory.casefold() not in {"", "docs", "biz-flow"}:
        return directory
    roots = {endpoint["path"].lstrip("/").partition("/")[0] for endpoint in endpoints}
    if len(roots) == 1:
        root = next(iter(roots))
        if root.casefold() != "api" and not re.fullmatch(r"v\d+", root, re.IGNORECASE):
            return root
    return ""


def _legacy_groups(entries, manifest, mapping, refs):
    profiles, tags = {}, []
    for entry in entries:
        module_id = _package(entry.get("id"))
        if module_id in profiles:
            raise ValueError(f"业务包 ID 冲突：{module_id}")
        profiles[module_id] = {**entry, "name": entry.get("name") or module_id, "ownership": "legacy_tag"}
        tags.append({**entry, "id": module_id.replace("_", "-")})
    grouped = partition_manifest({**manifest, "endpoints": [dict(row) for row in manifest["endpoints"]]},
                                 {**mapping, "modules": tags})
    assignments = {key: sorted(grouped[key.replace("_", "-")], key=lambda row: (row["path"], row["method"], row["id"]))
                   for key in sorted(profiles)}
    for key, rows in assignments.items():
        for row in rows:
            row["module"] = key
        profiles[key]["evidence"] = _locations(set().union(*(refs[row["id"]] for row in rows)))
    return _metadata(profiles, assignments), assignments


def _metadata(profiles, grouped):
    return {key: {**profiles[key], "id": key, "endpoint_ids": [row["id"] for row in rows]}
            for key, rows in grouped.items()}


def group_endpoints(manifest, rules, *, mapping=None, previous=None, entry_refs=None, reviewed=None,
                    review_candidates=None):
    """返回业务包元数据及端点清单，可用显式方案处理命名和拆并。"""
    endpoints = sorted(manifest["endpoints"], key=lambda row: (row["path"], row["method"], row["id"]))
    by_id = {row["id"]: row for row in endpoints}
    if len(by_id) != len(endpoints) or len({_operation(row) for row in endpoints}) != len(endpoints):
        raise ValueError("OpenAPI 端点 ID 或 HTTP 操作冲突")
    refs = _design_refs(rules, by_id)
    for eid, locations in (entry_refs or {}).items():
        if eid in by_id and not refs[eid]:
            refs[eid].update(locations)
    reviewed = reviewed or {}
    documents = {item["path"]: item.get("sha256") for item in rules.get("documents", [])}
    entries = []
    profiles, claims = {}, {}
    if mapping is not None:
        entries = _list(mapping.get("modules") if isinstance(mapping, dict) else None, "modules")
        if any(not isinstance(row, dict) for row in entries):
            raise ValueError("modules 中的业务包必须为映射")
        if (entries and not mapping.get("business_plan")
                and all((_LEGACY_FIELDS & row.keys()) and not (_PLAN_FIELDS & row.keys()) for row in entries)):
            return _legacy_groups(entries, manifest, mapping, refs)
        profiles, claims = _explicit_groups(entries, by_id, refs, documents, reviewed)

    accepted = _accepted_sources(rules)
    old_owner = _old_owners(previous)
    automatic = defaultdict(list)
    errors = []
    sources_by_endpoint = {eid: sorted({file for file, _ in refs[eid]}) for eid in by_id}
    candidates = [{"endpoint_id": eid, "operation": _operation(endpoint), "evidence": _locations(refs[eid]),
                   "candidate_modules": [{"file": file, "name": (accepted or {}).get(file, {}).get("name")}
                                          for file in sources_by_endpoint[eid]],
                   **(review_candidates or {}).get(eid, {})}
                  for eid, endpoint in by_id.items()]
    inherited, retained = _reuse_explicit_groups(previous, by_id, refs, documents, candidates, profiles, claims, reviewed)
    profiles.update(inherited)
    claims.update(retained)
    for eid, endpoint in by_id.items():
        if eid in claims:
            continue
        files = sources_by_endpoint[eid]
        if len(files) != 1:
            errors.append(f"{_operation(endpoint)} " + (f"设计归属冲突（{', '.join(files)}）" if files else "缺少归属证据"))
            continue
        source = files[0]
        if accepted is not None and source not in accepted:
            errors.append(f"{_operation(endpoint)} 的证据不属于验收模块：{source}")
            continue
        automatic[source].append(eid)

    for file, ids in sorted(automatic.items()):
        accepted_module = (accepted or {}).get(file)
        if accepted_module:
            source_name = accepted_module.get("name")
            name = accepted_module.get("display_name") or source_name
        else:
            source_name = name = _file_name(file, [by_id[eid] for eid in ids])
        old_ids = {old_owner[eid] for eid in ids if eid in old_owner}
        if len(old_ids) > 1:
            errors.append(f"{file} 涉及多个历史业务包（{', '.join(sorted(old_ids))}），需确认合并或拆分")
            continue
        module_id = next(iter(old_ids), None) or _auto_package(source_name)
        if not module_id:
            errors.append(f"{file} 无法从已验收证据确定可移植的业务包 ID")
            continue
        if module_id in profiles:
            errors.append(f"业务包 ID {module_id!r} 冲突，需为 {file} 及 {profiles[module_id]['name']!r} 明确归属")
            continue
        if not name and old_ids:
            name = previous["modules"].get(module_id, {}).get("name")
        if not name:
            errors.append(f"{file} 缺少可展示的业务名称")
            continue
        profiles[module_id] = {"name": _display(name), "ownership": "accepted_module" if accepted_module else "design_source",
                               "evidence": _locations(set().union(*(refs[eid] for eid in ids)))}
        claims.update(dict.fromkeys(ids, module_id))
    if errors:
        raise GroupingError("；".join(errors) + "。请在候选中提交包含端点及引用的明确业务分组", candidates)

    grouped = {module_id: [] for module_id in sorted(profiles)}
    for eid, endpoint in by_id.items():
        grouped[claims[eid]].append({**endpoint, "module": claims[eid]})
    return _metadata(profiles, grouped), grouped
