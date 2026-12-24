"""Canonical source facts. Adapters are statically registered and fail closed."""
from __future__ import annotations
import ast
import hashlib
import json
import sys
from collections import Counter
from dataclasses import asdict
from ..core.redaction import redact
from ..core.artifacts import state_root, write_json
from ..core.syntax import normalized, parser_versions
from ..core.schema import BIZ_FLOW_SCHEMA_VERSION
from .git import source_view

ADAPTER_VERSION = "6.8.0"
# 事实生成算法变化时递增，避免复用旧语义的持久化缓存。
# 缓存标识不包含 BIZ_FLOW_SCHEMA_VERSION，而每条事实的 schema_version 取自它：
# schema 升级（9 -> 10）时必须同时递增本版本，否则命中旧缓存后事实的
# schema_version 仍为旧值，会被 schema 的 const 校验拒绝。
FACTS_CACHE_VERSION = "6"
FACT_ARRAYS = ("calls", "branches", "persistence_actions", "effects", "outcomes")
RESOURCE_TYPES = {"relational_table", "document_collection", "kv_namespace", "search_index", "object_storage", "file_resource"}

# 这些缺口存在已注册的 source-rebuild 补证语义；其他缺口只能由 Agent
# 在固定源码快照上解释，不能通过 evidence_request 改写冻结事实。
FACT_REBUILD_GAP_CODES = frozenset({
    "OUTCOME_UNRESOLVED", "PERSISTENCE_OBJECT_UNRESOLVED", "BRANCH_LINE_UNRESOLVED",
    "CALL_BINDING_AMBIGUOUS", "CALLBACK_BINDING_UNRESOLVED",
})


def canonical_source_fragment(text: str, line: int, end_line: int) -> str:
    """返回固定提交行区间的唯一文本表示（UTF-8、LF、保留行内空白）。"""
    if not isinstance(line, int) or not isinstance(end_line, int) or line < 1 or end_line < line:
        raise ValueError("SOURCE_FRAGMENT_RANGE_INVALID")
    lines = str(text).splitlines()
    if end_line > len(lines):
        raise ValueError("SOURCE_FRAGMENT_RANGE_INVALID")
    return "\n".join(lines[line - 1:end_line])


def canonical_source_hash(text: str, line: int, end_line: int) -> str:
    return hashlib.sha256(canonical_source_fragment(text, line, end_line).encode("utf-8")).hexdigest()


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def stable_id(prefix, *parts):
    return prefix + "-" + digest(parts)[:20]


def gap_group_key(gap, facts=None):
    """Return a deterministic, language-neutral grouping key for a static gap."""
    owner = ""
    if facts:
        target = str(gap.get("target_id") or "")
        for call in facts.get("calls", []):
            if target in {call.get("fact_id"), call.get("context_id")}:
                details = call.get("details") or {}
                owner = str(details.get("target_owner") or details.get("receiver_type") or "")
                if details.get("delegation"):
                    owner = digest([owner, details.get("target"), details.get("method"), details.get("arguments"),
                                    details.get("parent_context"), call.get("conditions"), call.get("phase"),
                                    gap.get("candidates"), details["delegation"]["target_refs"]])
                break
    return (str(gap.get("code") or ""), owner or str(gap.get("target_id") or ""))


def group_gaps(gaps, facts=None):
    """Group static findings while retaining every finding and source reference."""
    grouped = {}
    for gap in gaps or []:
        key = gap_group_key(gap, facts)
        grouped.setdefault(key, []).append(gap)
    result = []
    for key, members in sorted(grouped.items(), key=lambda item: item[0]):
        finding_ids = [item["finding_id"] for item in members]
        source_refs = list(dict.fromkeys(ref for item in members for ref in item.get("evidence_refs", [])))
        question = str(members[0].get("question") or "").strip()
        result.append({
            "group_id": stable_id("GG", *key),
            "code": key[0],
            "question": question,
            "finding_ids": finding_ids,
            "source_refs": source_refs,
            "suggested_review": "核对调用点、声明签名和入口业务边界；可给出 resolved/boundary/unresolved",
        })
    return result


def trim_cache(directory, limit=128):
    """Bound rebuildable caches; never touch run or recovery artifacts."""
    files = [p for p in directory.glob("*.json") if len(p.stem) == 64
             and all(c in "0123456789abcdef" for c in p.stem) and not p.is_symlink()]
    ordered = []
    for path in files:
        try:
            ordered.append((path.stat().st_mtime_ns, path))
        except FileNotFoundError:
            continue  # Another process may have already pruned this cache.
    for _, path in sorted(ordered)[:-limit]:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            # 并发测试/命令可能同时在清理同一个可重建缓存；不能因此中断主流程。
            continue


class Facts:
    def __init__(self, scan, entry, sources, hints=(), budget=2000):
        self.scan, self.entry, self.sources, self.budget = scan, entry, sources, budget
        self.ordinals, self.stack, self.background, self.count = Counter(), [], [], 0
        self.call_nodes = {}
        self.hints = {h["target_id"]: h for h in hints if h["entry_id"] == entry.entry_id}
        self.value = {
            "schema_version": int(BIZ_FLOW_SCHEMA_VERSION), "entry_id": entry.entry_id, "source_commit": scan.git.target,
            "source_fingerprint": scan.source_fingerprint, "adapter_version": ADAPTER_VERSION,
            "registration": {"kind": entry.kind, "identifier": entry.identifier, "handler": entry.handler,
                "business_name": entry.business_name, "trigger_summary": entry.trigger_summary,
                "source_evidence": entry.source_evidence},
            "participants": [], "sources": [], **{k: [] for k in FACT_ARRAYS}, "flow": [], "gaps": [],
            "coverage": {"scope": "selected-entry-reachable", "complete": False, "assessment_required": False,
                         "persistence": "unknown",
                         "limitations": ["static conditional reachability; no general path satisfiability or concurrency proof"]},
        }
        if entry.file.endswith(".java"):
            self.value["adapter_dependencies"] = {"tree-sitter": parser_versions("java")[0],
                "tree-sitter-java": parser_versions("java")[1]}
        elif entry.file.endswith((".ts", ".tsx", ".js", ".jsx", ".go")):
            language = "go" if entry.file.endswith(".go") else "typescript" if entry.file.endswith((".ts", ".tsx")) else "javascript"
            self.value["adapter_dependencies"] = {"tree-sitter": parser_versions(language)[0],
                "tree-sitter-" + language: parser_versions(language)[1]}
        else:
            self.value["adapter_dependencies"] = {"python-ast": __import__("sys").version.split()[0]}

    def source(self, file, node, identity, raw=None):
        raw = self.sources[file].encode() if raw is None else raw
        if isinstance(node, ast.AST):
            semantic = ast.dump(node, include_attributes=False)
            line, end = node.lineno, getattr(node, "end_lineno", node.lineno)
        else:
            semantic = raw[node.start_byte:node.end_byte].decode("utf-8") if node.type in {"line_comment", "block_comment"} else normalized(node, raw)
            line, end = node.start_point.row + 1, node.end_point.row + 1
        ref = stable_id("S", file, identity, semantic)
        if isinstance(node, ast.Call) or getattr(node, "type", None) in {"method_invocation", "call_expression"}:
            self.call_nodes[ref] = node
        proof = {"evidence_id": ref, "file": file, "line": line, "end_line": end,
                 "content_hash": canonical_source_hash(self.sources[file], line, end), "declaration_id": identity}
        if proof not in self.value["sources"]:
            self.value["sources"].append(proof)
        return ref

    def participant(self, identity, role, refs=()):
        pid = stable_id("A", identity, role)
        item = next((item for item in self.value["participants"]
                     if item["identity"] == identity and item["role"] == role), None)
        if item is None:
            item = {"participant_id": pid, "identity": identity, "role": role,
                    "evidence_refs": []}
            self.value["participants"].append(item)
        item["evidence_refs"] = list(dict.fromkeys([*item.get("evidence_refs", []), *refs]))
        return pid

    def register_trigger_participants(self):
        """登记消息主题等入口级中间件，证据来自固定源码快照。"""
        if self.entry.kind != "message" or not self.entry.identifier or self.entry.identifier == "代码中未确认":
            return
        topic_refs = []
        candidates = sorted(
            (file, source) for file, source in self.sources.items()
            if self.entry.identifier in source and "/test/" not in file.replace("\\", "/")
        )
        if candidates:
            topic_refs.append(self.source_document(candidates[0][0], "message-topic:" + self.entry.identifier))
        self.participant(self.entry.identifier, "middleware", topic_refs)

    def source_document(self, file, identity):
        end_line = max(1, len(self.sources[file].splitlines()))
        content_hash = canonical_source_hash(self.sources[file], 1, end_line)
        ref = stable_id("S", file, identity, content_hash)
        proof = {"evidence_id": ref, "file": file, "line": 1,
            "end_line": end_line,
            "content_hash": content_hash, "declaration_id": identity}
        if proof not in self.value["sources"]:
            self.value["sources"].append(proof)
        return ref

    def add(self, array, typ, source, context, phase, controls, details, refs=()):
        key = (array, typ, source, context, digest(details))
        ordinal = self.ordinals[key]
        self.ordinals[key] += 1
        fid = stable_id({"branches": "B", "persistence_actions": "P", "outcomes": "O", "calls": "C", "effects": "E"}[array], *key, ordinal)
        item = {"fact_id": fid, "type": typ, "context_id": context, "phase": phase,
                "conditions": list(controls), "evidence_refs": list(dict.fromkeys([source, *refs])), "details": details}
        self.value[array].append(item)
        return item

    def step(self, kind, fact, controls=(), arm=""):
        self.value["flow"].append({"step_id": stable_id("T", fact["fact_id"], kind, len(self.value["flow"])),
            "kind": kind, "fact_id": fact["fact_id"], "context_id": fact["context_id"],
            "phase": fact["phase"], "controls": list(controls), "arm": arm})

    def gap(self, code, source, context, question, candidates=(), controls=(), disposition=None):
        base_id = stable_id("G", self.entry.entry_id, code, source, context)
        candidates, controls = list(candidates), list(controls)
        for existing in self.value["gaps"]:
            if (existing["code"], existing["evidence_refs"], existing["target_id"],
                    existing["question"], existing["candidates"], existing["controls"]) == (
                    code, [source], context, question, candidates, controls):
                return existing
        finding_id = base_id
        # 同一调用上下文可能产生不同问题（例如不同候选/控制条件）。
        # 保留首个稳定 ID，碰撞时把完整问题载荷纳入 ID，避免 findings
        # 互相覆盖而无法由 Agent 逐项对账。
        if any(item["finding_id"] == base_id for item in self.value["gaps"]):
            finding_id = stable_id("G", self.entry.entry_id, code, source, context,
                                  question, candidates, controls)
        # 通用缺口只有在适配器确认了具体可重建语义时才允许 typed
        # evidence_request；未知语义继续由 Agent assessment 处理。
        finding = {"finding_id": finding_id, "code": code,
                   "disposition": disposition or ("fact_rebuild_required" if code in FACT_REBUILD_GAP_CODES else "agent_assessable"),
                   "critical": True, "target_id": context, "question": question,
                   "evidence_refs": [source], "candidates": candidates, "controls": controls}
        if finding not in self.value["gaps"]:
            self.value["gaps"].append(finding)
        return finding

    def outcome(self, typ, source, context, phase, controls, expression="", refs=()):
        item = self.add("outcomes", typ, source, context, phase, controls,
            {"expression": expression, "observed_by_entry": phase == "entry" and typ in {"entry_response", "normal_completion", "async_submission", "async_rejection"}, "meaning": typ,
             "guarantee": "conditional static fact"}, refs)
        self.step("outcome", item, controls)
        return item

    def outbound(self, call, system, endpoint, refs=()):
        """A declared/literal destination proves an attempt, never delivery."""
        call["type"] = "external_api"
        call["details"].update(target_owner=system, endpoint=endpoint, may_throw=True)
        call["evidence_refs"] = list(dict.fromkeys([*call["evidence_refs"], *refs]))
        self.participant(system, "external", refs)
        effect = self.add("effects", "external_call_attempt", call["evidence_refs"][0], call["context_id"],
            call["phase"], call["conditions"], {"system": system, "endpoint": endpoint, "delivery": "not established"}, refs)
        self.step("state_change", effect, call["conditions"])

    def finish(self):
        from .delegation import freeze_delegations
        freeze_delegations(self)
        for participant in self.value["participants"]:
            identity, role = participant["identity"], participant["role"]
            refs = list(participant.get("evidence_refs") or [])
            if role in {"storage", "middleware"}:
                refs.extend(ref for action in self.value["persistence_actions"]
                            if action["details"].get("resource_name") == identity
                            for ref in action["evidence_refs"])
            elif role == "executor":
                refs.extend(ref for effect in self.value["effects"]
                            if effect["details"].get("executor_name") == identity
                            for ref in effect["evidence_refs"])
            elif role == "caller":
                refs.extend(s["evidence_id"] for s in self.value["sources"][:1])
            elif role == "external":
                refs.extend(ref for call in self.value["calls"]
                            if call["details"].get("target_owner") == identity
                            for ref in call["evidence_refs"])
            else:
                separator = ":" if self.entry.file.endswith(".py") else "."
                refs.extend(s["evidence_id"] for s in self.value["sources"]
                            if s["declaration_id"] == identity or s["declaration_id"].startswith(identity + separator))
            participant["evidence_refs"] = list(dict.fromkeys(refs))
        self.value["coverage"]["complete"] = not self.value["gaps"]
        self.value["coverage"]["assessment_required"] = bool(self.value["gaps"])
        self.value["coverage"]["persistence"] = ("proven" if self.value["persistence_actions"] else
            "none_in_verified_scope" if not self.value["gaps"] else "unknown")
        return redact(self.value)


def collect_evidence(scan, *, hints=(), sources=None, budget=2000):
    from .java_behavior import JavaIndex, JavaFacts
    from .python_behavior import PythonFacts
    from .tree_behavior import TreeFacts
    cache = None
    if sources is None:
        identity = digest([str(scan.root.resolve()), scan.git.target, scan.source_fingerprint,
            ADAPTER_VERSION, FACTS_CACHE_VERSION, sys.version, parser_versions("java"), parser_versions("typescript"), parser_versions("go"),
            [asdict(entry) for entry in scan.entries], list(hints), budget])
        cache = state_root() / "biz-flow" / "facts-cache" / (identity + ".json")
        try:
            saved = json.loads(cache.read_text(encoding="utf-8"))
            if saved["identity"] == identity and saved["checksum"] == digest(saved["facts"]):
                print(f"progress stage=evidence completed={len(scan.entries)} total={len(scan.entries)} cache=hit", file=sys.stderr)
                return saved["facts"]
        except (OSError, ValueError, KeyError, TypeError):
            pass
    if sources is None:
        with source_view(scan.root, scan.git.target, info=scan.git) as (root, _):
            sources = {file: (root / file).read_text(encoding="utf-8") for file in scan.files}
    index = JavaIndex(sources)
    python_index = None
    result = {}
    print(f"progress stage=evidence completed=0 total={len(scan.entries)} cache=miss", file=sys.stderr)
    for completed, entry in enumerate(scan.entries, 1):
        if entry.file.endswith(".java"):
            adapter = JavaFacts(scan, entry, sources, hints, budget, index=index)
        elif entry.file.endswith(".py"):
            adapter = PythonFacts(scan, entry, sources, hints, budget, index=python_index)
            python_index = (adapter.definitions, adapter.parents, adapter.shadowed)
        elif entry.file.endswith((".ts", ".tsx", ".js", ".jsx", ".go")):
            adapter = TreeFacts(scan, entry, sources, hints, budget)
        else:
            adapter = Facts(scan, entry, sources, hints, budget)
            adapter.gap("SOURCE_ADAPTER_UNAVAILABLE", entry.entry_id, entry.entry_id, "No registered behavior adapter for this language")
        result[entry.entry_id] = adapter.analyze() if hasattr(adapter, "analyze") else adapter.finish()
        print(f"progress stage=evidence completed={completed} total={len(scan.entries)}", file=sys.stderr)
    if cache is not None:
        write_json(cache, {"identity": identity, "facts": result, "checksum": digest(result)})
        trim_cache(cache.parent)
    return result
