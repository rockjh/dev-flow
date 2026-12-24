"""核对候选提交的查证记录。业务含义由 Agent 审核，工具只绑定来源和作用域。"""
from __future__ import annotations

from ..core.redaction import redact
from . import baseline as base


IMPLEMENTATION = {"source", "test"}
OPEN = {"unresolved", "conflict", "characterization"}
EXECUTABLE = {"resolved"}


class FrozenReferences:
    """一个审核批次内只取一次同一来源，不在技术索引中保存原文。"""

    def __init__(self, root, service):
        version = base._load(root.parent, root)
        # 单仓没有 QA workspace 段：项目即测试仓根；design/protocol 都只读业务仓固定提交。
        self.workspace = bool(version.get("workspace"))
        self.project = version["workspace"]["project"] if self.workspace else str(root.parent)
        self.service = service
        self.repo = version["repositories"][service]
        self.binding = version["seal"]["bindings"][f"service:{service}"]
        self.docs = None
        self.files = {}

    def _bytes(self, kind, path):
        if kind in IMPLEMENTATION:
            return self.repo["commit"], base._material_bytes(self.repo, path)
        if kind == "protocol":
            if self.workspace:
                protocol = self.binding["openapi"]
                if path != protocol["path"] or path != base.openapi_path(self.service):
                    raise ValueError("协议证据不属于所选服务")
                pin = {"root": self.project, "commit": protocol["qa_commit"]}
                data = base._material_bytes(pin, path)
                if base._hash(data) != protocol["sha256"]:
                    raise ValueError("协议证据与冻结摘要不一致")
                return pin["commit"], data
            protocol = self.binding.get("materials", {}).get("openapi")
            if (not isinstance(protocol, dict) or path != protocol.get("relative_path")
                    or not isinstance(protocol.get("sha256"), str)):
                raise ValueError("协议证据不属于所选服务的固定提交材料")
            data = base._material_bytes(self.repo, path)
            if base._hash(data) != protocol["sha256"]:
                raise ValueError("协议证据与冻结摘要不一致")
            return self.repo["commit"], data
        if kind != "design":
            raise ValueError("未知的查证来源")
        if self.docs is None:
            expected = self.binding["design"]
            accepted, self.docs, _ = base.accepted_for(self.project, self.service, self.repo,
                                                       workspace=self.workspace, run_id=expected["run_id"])
            if accepted != expected:
                raise ValueError("业务设计验收绑定已改变")
        if path not in self.docs or not path.endswith(".md"):
            raise ValueError("未在本服务的已验收文档内找到引用")
        return self.repo["commit"], self.docs[path]

    def resolve(self, reference):
        kind, file, start = reference["kind"], reference["file"], reference["line"]
        end = reference.get("end_line", start)
        if (not isinstance(file, str) or base._relative(file).as_posix() != file or
                type(start) is not int or type(end) is not int or start < 1 or end < start):
            raise ValueError("证据必须使用冻结来源的相对路径和有效行范围")
        key = ("source" if kind in IMPLEMENTATION else kind, file)
        if key not in self.files:
            revision, data = self._bytes(kind, file)
            if b"\0" in data:
                raise ValueError("二进制材料不能作为行引用")
            self.files[key] = revision, base._hash(data), data.decode("utf-8-sig").splitlines()
        revision, digest, lines = self.files[key]
        if end > len(lines) or not any(line.strip() for line in lines[start - 1:end]):
            raise ValueError(f"证据范围越界或没有内容：{file}:{start}-{end}")
        if reference.get("sha256", digest).lower() != digest:
            raise ValueError(f"证据文件摘要不符：{file}")
        return {"kind": kind, "file": file, "line": start, "end_line": end, "commit": revision, "sha256": digest}


def _validate(item, ref):
    status, basis = item["status"], item["basis"]
    if (status not in OPEN | EXECUTABLE or basis not in {"explicit", "derived", "unknown"}
            or not item["conclusion"].strip() or not item["sources"] or redact(item) != item):
        raise ValueError("查证结论、来源或证据等级无效，禁止写入敏感信息")
    if status != "resolved" and not item.get("question", "").strip():
        raise ValueError("未决事项必须说明缺少的决定性事实")
    kinds = {source["kind"] for source in item["sources"]}
    if status in EXECUTABLE | {"characterization"}:
        if basis == "unknown" or not kinds & IMPLEMENTATION:
            raise ValueError("可执行补证需要固定版本的实现或已有测试依据")
        if status == "resolved" and not ref["rules"] and not kinds & {"protocol", "design"}:
            raise ValueError("仅有实现证据时请使用 characterization，不得冒充已确认的业务预期")
    if ("effect" in item and (item["effect"] not in {"read", "write", "unknown"}
                              or "source" not in kinds or not item.get("conditions", "").strip())):
        raise ValueError("操作影响需要源码引用和明确适用条件")
    if status in EXECUTABLE and item.get("effect") == "unknown":
        raise ValueError("操作影响不明时必须保留未决，不能标记为可执行")


def apply_reviews(root, service, detail, reviews):
    if not reviews:
        return set()
    frozen = FrozenReferences(root, service)
    table = detail.setdefault("review_sources", {})
    updated = set()
    for item in reviews:
        key = item["case_id"]
        ref = detail["cases"].get(key)
        if (not ref or ref["endpoint_id"] != item["endpoint_id"] or key in updated
                or item["endpoint_id"] not in detail["endpoints"]):
            raise ValueError(f"用例重复或与原协议操作不匹配：{key}")
        _validate(item, ref)
        if item["status"] in OPEN and key in detail["runnable_cases"]:
            raise ValueError(f"已审核脚本不能仅靠查证结论取消：{key}")
        record = {k: item[k] for k in ("status", "basis", "conclusion", "question", "effect", "conditions") if k in item}
        ids = []
        for source in item["sources"]:
            bound = frozen.resolve(source)
            identifier = base._digest(bound)
            if identifier in ids:
                raise ValueError(f"同一用例重复引用相同证据：{key}")
            table[identifier] = bound
            ids.append(identifier)
        record["sources"] = ids
        record["commit"] = frozen.repo["commit"]
        record["endpoint_digest"] = detail["endpoints"][item["endpoint_id"]]["digest"]
        ref["review"] = record
        if item["status"] in OPEN:
            detail["pending_cases"][key] = item["question"]
        updated.add(key)
    referenced = {source for row in detail["cases"].values() for source in row.get("review", {}).get("sources", [])}
    detail["review_sources"] = {key: table[key] for key in sorted(referenced)}
    return updated


def reviewed_effects(service, detail, commit):
    effects = {}
    for key, ref in detail["cases"].items():
        record = ref.get("review")
        if not record:
            continue
        endpoint = detail["endpoints"][ref["endpoint_id"]]
        if record["commit"] != commit or record["endpoint_digest"] != endpoint["digest"]:
            raise ValueError(f"查证记录与固定版本或协议不符：{key}")
        for identifier in record["sources"]:
            if base._digest(detail["review_sources"][identifier]) != identifier:
                raise ValueError(f"查证来源摘要失效：{key}")
        if record["status"] in EXECUTABLE and "effect" in record:
            effects[key, service, endpoint["method"], endpoint["path"]] = record["effect"]
    return effects


def bind_case(row, ref, fresh):
    """把已经复核的实际调用及断言绑定到用例，改动后不能复用旧读写批准。"""
    record = ref.get("review")
    if not record:
        return
    if record["status"] not in EXECUTABLE:
        raise ValueError(f"未决结论不能激活业务脚本，须在候选中重新复核：{row['id']}")
    signature = base._digest([{k: v for k, v in op.items() if k not in {"line", "protocol_peers"}}
                              for op in row["operations"]])
    # 同包 data.json 的实际入参也属于调用条件；只改 JSON 不允许沿用旧复核。
    data_signature = row.get("data_digest")
    if fresh:
        record["operation_digest"] = signature
        if data_signature is not None:
            record["data_digest"] = data_signature
    elif record.get("operation_digest") != signature or record.get("data_digest") != data_signature:
        raise ValueError(f"调用条件或断言已改变，须重新复核：{row['id']}")
