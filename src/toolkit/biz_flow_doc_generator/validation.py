"""Strict analysis binding, semantic request gates, and canonical asset checks."""
import hashlib
import re
import unicodedata
from pathlib import Path

from ..core.schema import BIZ_FLOW_ENTRY_ANALYSIS_SCHEMA, BIZ_FLOW_EVIDENCE_REQUEST_SCHEMA, validate_schema
from ..core.lifeline import lifeline_boundary_problems, message_resource_problems
from ..core.sequence import TRANSPARENT_BACKGROUND_RECT, validate_sequence
from .evidence import digest, FACT_ARRAYS
from .presentation import validate_presentation
from .activation import activation_syntax_errors

# 业务文案门禁：套话、技术术语和虚构角色都会让读者误判真实执行边界。
BUSINESS_TEXT_TECHNICAL = ("收敛", "透传", "落库", "兜底", "封装", "实例化", "注入", "单例",
                           "幂等", "序列化", "反序列化", "重载", "回调链")
_BUSINESS_BOILERPLATE = re.compile(r"执行当前分支(?:处理)?|当前分支处理|(?:触发|进行|执行)?业务(?:处理)?")
_GENERIC_PURPOSE = re.compile(
    r"业务目的|(?:处理|执行)?(?:◇)?(?:业务)?请求|(?:◇)?处理逻辑|处理◇(?:业务)?请求"
    r"|◇(?:的)?(?:完整|全部)?(?:执行|处理)(?:路径|流程)|(?:complete|full)executionpath(?:for|of)◇"
)
_GENERIC_BRANCH_COPY = re.compile(
    r"(?:按|依据)(?:该|◇|当前)?条件(?:选择|执行)(?:◇)?(?:的|对应)?处理(?:路径|流程)?"
    r"|(?:如果|若|当)?◇(?:入口)?(?:的|对应)?(?:处理|执行)?(?:条件|规则)(?:不?成立|不?满足|不?通过)?"
    r"|(?:不?满足|符合)◇(?:入口)?(?:的|对应)?(?:处理|执行)?(?:条件|规则)"
    r"|(?:执行|处理|进入|完成|开展|进行)(?:◇(?:入口)?(?:的|对应)?(?:处理|执行|逻辑|流程|路径|分支)|当前分支)"
    r"|(?:执行|处理|进入|完成|开展|进行)◇入口(?:对应)?(?:处理|执行|逻辑|流程|路径|分支)?"
    r"|(?:跳过|继续处理|遍历)(?:当前项|下一项|当前批次)|返回(?:当前分支|◇(?:入口)?(?:的|对应)?处理)结果"
)
_STAGE_NUMBER = r"[0-9一二三四五六七八九十零〇两百千]+"
_NUMBERED_STAGE = re.compile(
    rf"(?:处理|执行|业务)?(?:阶段|子流程|步骤|流程|stage|phase|subflow|step)[-:#]?{_STAGE_NUMBER}"
    rf"|第?{_STAGE_NUMBER}(?:个)?(?:阶段|子流程|步骤|流程)"
)
BUSINESS_ROLE_WORDS = ("上报方", "上报者", "调用方", "被调用方", "上游", "下游", "外部系统", "第三方系统",
                       "内部服务", "业务系统", "前置系统", "中间件", "依赖方")
BUSINESS_DATABASE_GENERIC = ("数据库", "账号库", "会话库", "数据存储", "存储", "内存", "需确认具体表名", "表")
_BUSINESS_PLACEHOLDER = re.compile(
    r"(?:条件\d+(?:不?成立|不?满足|不?通过)?|返回条件\d+结果|其他情况|默认情况|默认分支|条件不满足或异常|接收接口请求|返回接口结果|入口结果)",
    re.IGNORECASE,
)
_DIAGRAM_CONTROL = re.compile(r"(alt|else|opt|loop|par|and)(?:\s+(.*))?$")
_DIAGRAM_MESSAGE = re.compile(r"(\w+)\s*(-->>|->>|-->|->|--\)|-\))\s*[+-]?\s*(\w+)\s*:\s*(.+)$")
_DIAGRAM_DECLARATION = re.compile(r"(?:participant|actor)\s+(\w+)(?:\s+as\s+(.+))?$")
_DIAGRAM_EVIDENCE = re.compile(r"%%\s*evidence:\s*(\S+)\s*$")
# 数据库连线的业务口径：写出精确表名和中文业务说明，并出现读写动作。
# 动作词可以写在表名之前（“查询 t_user（用户表）是否存在”），也可以写在
# 说明之后（“t_user（用户表）查询用户名是否存在”），两种顺序都要求同一组事实。
_BUSINESS_DATABASE_OBJECT = re.compile(r"`?[A-Za-z][\w.:-]*`?(?:\s|<br/>)*（[^）]+）")
_PERSISTENCE_READ = re.compile(r"查询|读取|统计|获取|扫描|比对|检索|查找|打开|下载|\b(?:query|read|select|count|get|find|scan|download)\b", re.I)
_PERSISTENCE_WRITE = re.compile(r"写入|更新|插入|删除|保存|标记|创建|回写|修改|登记|移除|清除|上传|\b(?:write|update|insert|delete|save|create|upsert|set|upload)\b", re.I)
_PERSISTENCE_BOUNDARIES = {
    "relational_table": {"database"},
    "document_collection": {"database", "middleware", "external"},
    "search_index": {"database", "middleware", "external"},
    "object_storage": {"database", "middleware", "external"},
    "kv_namespace": {"middleware", "database"},
    "file_resource": {"service", "middleware", "external"},
}
BUSINESS_IMPLEMENTATION_NAME = re.compile(
    r"(?i)(?:^|[_$.-])(controller|application|repository|repo|mapper|dao|serviceimpl|sdk|wrapper|worker)(?:$|[_$.-])"
    r"|(?:Controller|Application|Repository|Mapper|Dao|ServiceImpl|Sdk|Wrapper|Worker)$"
    # 驼峰类名后缀表示项目内部实现类（领域服务、适配器、仓储、客户端等），
    # 与网关/微服务的短横线小写身份区分开，避免把内部类画成生命线。
    r"|^[A-Z][A-Za-z0-9]*(?:Service|Adapter|Support|Handler|Repository|Mapper|Dao|Controller|Application"
    r"|Impl|Client|Manager|Factory|Planner|Evaluator|Codec|Aggregator|Executor|Listener|Job)$"
)
_BUSINESS_FORBIDDEN_LIFELINE_KINDS = {
    "component": "BUSINESS_COMPONENT_LIFELINE_FORBIDDEN",
    "executor": "BUSINESS_EXECUTOR_LIFELINE_FORBIDDEN",
}
_GAP_EXPLANATION_GENERIC = ("源码已确认", "已确认执行边界", "由源码确认", "符合预期", "无影响", "正常处理", "边界内")
_LIFELINE_LABEL_UNSAFE = re.compile(r"[\s|;<>\u0000-\u001f]")
_QUALIFIED_CLASS_NAME = re.compile(r"[a-z][\w$]*(\.[A-Za-z_$][\w$]*)+")


def _visible_rows(rows):
    """阅读层表格只读取业务分支；技术守卫不进入读者可见文案校验。"""
    return [row for row in rows or [] if str(row.get("visibility") or "business") == "business"]


def _copy_shape(value):
    text = unicodedata.normalize("NFKC", str(value or "")).casefold().replace("<br/>", "")
    return re.sub(r"\s+", "", text).strip("。.!！？?:：")


def _entry_copy_shapes(value, entry_names):
    shape = _copy_shape(value)
    yield shape
    for name in entry_names:
        if name and name in shape:
            yield shape.replace(name, "◇").translate(str.maketrans("", "", "`‘’“”\"「」『』"))


def _text_errors(value, errors, entry_names=(), *, purpose=False):
    raw = str(value or "")
    shape = _copy_shape(raw)
    if _BUSINESS_BOILERPLATE.fullmatch(shape):
        errors.append("BUSINESS_TEXT_BOILERPLATE")
    if any(token in raw for token in BUSINESS_TEXT_TECHNICAL):
        errors.append("BUSINESS_TEXT_TECHNICAL_TERM")
    if _BUSINESS_PLACEHOLDER.fullmatch(shape):
        errors.append("BUSINESS_TEXT_PLACEHOLDER")
    shapes = list(_entry_copy_shapes(raw, entry_names))
    if any(_GENERIC_BRANCH_COPY.fullmatch(item) for item in shapes):
        errors.append("BUSINESS_TEXT_GENERIC_BRANCH")
    if purpose and any(_GENERIC_PURPOSE.fullmatch(item.removeprefix("业务目的:")) for item in shapes):
        errors.append("BUSINESS_PURPOSE_GENERIC")


def _reader_sections(flow):
    presentation = flow.get("presentation")
    if presentation:
        return [presentation["overview"], *presentation["subflows"]]
    return [flow]


def _business_copy_errors(flow, review, entry_names, errors):
    title = str(flow.get("title") or "").strip()
    _text_errors(title, errors)
    if _QUALIFIED_CLASS_NAME.fullmatch(title):
        errors.append("BUSINESS_TEXT_QUALIFIED_CLASS_NAME")
    for lifeline in flow.get("lifelines") or []:
        if lifeline.get("label"):
            _text_errors(lifeline["label"], errors)
    for section in [flow, *(_reader_sections(flow) if flow.get("presentation") else [])]:
        for row in _visible_rows(section.get("matrix")):
            for key in ("condition", "behavior", "result"):
                _text_errors(row.get(key), errors, entry_names)
        for key in ("purpose", "input", "outcome", "failure"):
            if section.get(key):
                _text_errors(section[key], errors, entry_names, purpose=key == "purpose")
        if section is not flow and section.get("title"):
            _text_errors(section["title"], errors)
            if _NUMBERED_STAGE.fullmatch(_copy_shape(section["title"])):
                errors.append(f"BUSINESS_SUBFLOW_TITLE_GENERIC: {section['id']}")
    for key, item in review.items():
        _text_errors(item.get("text"), errors, entry_names, purpose=key == "purpose")


def _diagram_statements(diagram):
    for line in str(diagram).replace("\r\n", "\n").replace("\r", "\n").splitlines():
        value = line.strip()
        if value and not value.startswith("%%"):
            yield value


def _evidenced_statements(diagram):
    pending = set()
    blocks = []  # True 为透明背景块，False 为需要证据的控制块。
    for raw in diagram.splitlines():
        line = raw.strip()
        if match := _DIAGRAM_EVIDENCE.fullmatch(line):
            pending.add(match[1])
        if line == TRANSPARENT_BACKGROUND_RECT:
            blocks.append(True)
            continue
        if line == "end" and blocks and blocks[-1]:
            blocks.pop()
            continue
        if control := _DIAGRAM_CONTROL.fullmatch(line):
            if control[1] in {"alt", "opt", "loop", "par"}:
                blocks.append(False)
            yield line, pending
            pending = set()
            continue
        if (_DIAGRAM_CONTROL.fullmatch(line) or _DIAGRAM_MESSAGE.fullmatch(line)
                or _DIAGRAM_DECLARATION.fullmatch(line) or line == "end" or line.startswith("Note ")):
            yield line, pending
            pending = set()
        if line == "end" and blocks and not blocks[-1]:
            blocks.pop()


def _business_diagram_errors(label, diagram, known, entry_names, errors):
    text = str(diagram).replace("\r\n", "\n").replace("\r", "\n")
    if ";" in text:
        errors.append("BUSINESS_DIAGRAM_SEMICOLON: " + label)
    lines = [line for line in text.splitlines() if line.strip()]
    if lines and lines[0].strip().startswith("%%{init:"):
        lines = lines[1:]
    if not lines or lines[0].strip() != "sequenceDiagram" or "autonumber" not in [line.strip() for line in lines[1:]]:
        errors.append("BUSINESS_DIAGRAM_INVALID: " + label)
        return
    for line, refs in _evidenced_statements(text):
        if line.startswith("Note "):
            errors.append("BUSINESS_DIAGRAM_NOTE_FORBIDDEN: " + label)
        keyword = line.split(None, 1)[0]
        if not refs:
            errors.append("DIAGRAM_EVIDENCE_MISSING: " + (keyword if keyword in {"else", "and"} else label))
        elif not refs <= known:
            errors.append("DIAGRAM_EVIDENCE_UNKNOWN: " + ",".join(sorted(refs - known)))
        for token in _diagram_message_text(line):
            _text_errors(token, errors, entry_names)
    # 无标签 else/and 是合法 Mermaid；确定性校验要求标签，结构检查前统一补齐。
    if validate_sequence(_labelled_arms(text)):
        errors.append("BUSINESS_DIAGRAM_INVALID: " + label)
    for error in activation_syntax_errors(text):
        errors.append(f"{error}: {label}")
    errors.extend(_alt_branch_result_errors(text))


def _labelled_arms(diagram: str) -> str:
    return re.sub(r"(?m)^(\s*)(else|and)\s*$", lambda match: f"{match[1]}{match[2]} 其他条件", str(diagram))


def _alt_branch_result_errors(diagram: str) -> list[str]:
    """每个 alt/else 分支都要有可见结果或终止便签，避免分支外误接成功返回。"""
    return ["BUSINESS_DIAGRAM_BRANCH_RESULT_MISSING" for arm in _branch_controls(
        _evidenced_statements(diagram), ()) if arm["keyword"] in {"alt", "else"} and not arm["has_message"]]


def _diagram_message_text(line):
    """取图内可见文案：参与者显示名、消息、便签和控制条件标签。"""
    declaration = re.match(r"(?:participant|actor)\s+\S+\s+as\s+(.+)$", line)
    if declaration:
        return [declaration[1]]
    message = re.match(r"\w+\s*(?:-->>|->>|-->|->)\s*\w*\s*:\s*(.+)$", line)
    if message:
        return [message[1]]
    note = re.match(r"Note\s+(?:over|right of|left of)\s+[\w,\s]+:\s*(.+)$", line)
    if note:
        return [note[1]]
    control = re.match(r"(?:alt|else|opt|loop|par|and)\s+(.+)$", line)
    return [control[1]] if control else []


def _business_lifeline_errors(flow, errors):
    lifelines = flow.get("lifelines") or []
    declared = [match[1] for match in (
        re.match(r"(?:participant|actor)\s+(\S+)\s+as\s+(.*)$", line) for line in _diagram_statements(flow.get("diagram") or ""))
        if match]
    if set(declared) != {str(item.get("alias")) for item in lifelines}:
        errors.append("BUSINESS_LIFELINE_DECLARATION_COVERAGE")
    # 领域允许类别比共享契约更窄；executor/storage/component 不能作为生命线。
    for item in lifelines:
        if str(item.get("kind") or "") not in {"caller", "service", "database", "middleware", "external"}:
            errors.append(f"BUSINESS_LIFELINE_BOUNDARY_INVALID: {item.get('alias')}:{item.get('kind')}")
    mapped = [{"alias": item.get("alias"), "role": item.get("kind"),
               "identity": item.get("name"), "evidence_ids": item.get("evidence_refs")}
              for item in lifelines]
    errors.extend(f"BUSINESS_{problem}" for problem in lifeline_boundary_problems(mapped))
    for item in lifelines:
        name = str(item.get("name") or "").strip()
        label = item.get("label")
        kind = str(item.get("kind") or "")
        if kind in _BUSINESS_FORBIDDEN_LIFELINE_KINDS:
            errors.append(f"{_BUSINESS_FORBIDDEN_LIFELINE_KINDS[kind]}: {name}")
        if label is not None and (not str(label).strip() or _LIFELINE_LABEL_UNSAFE.search(str(label))):
            errors.append("BUSINESS_LIFELINE_LABEL_UNSAFE: " + name)
        if BUSINESS_IMPLEMENTATION_NAME.search(name):
            errors.append("BUSINESS_IMPLEMENTATION_LIFELINE_FORBIDDEN: " + name)
        if kind == "storage":
            errors.append("BUSINESS_TABLE_LIFELINE_FORBIDDEN: " + name)
        if kind in {"database", "storage", "middleware", "executor"} and not str(label or "").strip():
            errors.append("BUSINESS_STORAGE_LABEL_REQUIRED: " + name)
        if kind == "storage" and str(label or "").strip() in BUSINESS_DATABASE_GENERIC:
            errors.append("BUSINESS_STORAGE_LABEL_NOT_DESCRIPTIVE: " + name)
        if any(word == name or (len(word) >= 3 and word in name) for word in BUSINESS_ROLE_WORDS):
            errors.append("BUSINESS_LIFELINE_ROLE_INVENTED: " + name)
    mixed = [line for line in _diagram_statements(flow.get("diagram") or "")
             if re.match(r"(?:participant|actor)\s", line) and "<br/>" in line]
    if mixed:
        errors.append("BUSINESS_LIFELINE_ALIAS_MIXED: " + re.match(r"(?:participant|actor)\s+(\S+)", mixed[0])[1])


_REQUIRED_FACT_LIFELINE_ROLES = {
    "middleware": {"middleware"},
    "external": {"external"},
    "storage": {"storage", "database"},
}


_KAFKA_LIFELINE = re.compile(r"(?i)(?:kafka|message[ _-]?queue|\bmq\b|消息队列)")
_KAFKA_TOPIC = re.compile(r"(?i)^(?=.*\btopic\b)(?=.*[A-Za-z][\w.-]{2,}).*$")
_TECHNICAL_DECLARATION = re.compile(r"^\s*participant\s+(\w+)\s+as\s+")
_PARTICIPANT_DECLARATION = re.compile(r"^\s*(?:participant|actor)\s+(\w+)\s+as\s+")
_ACTIVATION = re.compile(r"^\s*activate\s+(\w+)\s*$")
_ACTIVATION_SHORTHAND = re.compile(r"^\s*\w+\s*(?:-->>|->>|-->|->)\s*\+\s*(\w+)\s*:")


def _business_lifeline_completeness(flow, facts, errors):
    """按当前微服务、其他微服务、外部服务、中间件和数据库的阅读边界对账冻结事实。"""
    declared = {str(item.get("name") or "").strip(): item for item in flow.get("lifelines") or []}
    lifelines = list(flow.get("lifelines") or [])
    services = [item for item in lifelines if str(item.get("kind") or "") == "service"]
    # 当前应用边界不依赖语言、包名或命名约定：冻结事实里的 service 参与方是入口
    # 处理器及其内部实现类，微服务生命线必须是源码证明、且不等于这些内部身份的
    # 应用级组件。身份由 Agent 用固定提交里的构建元数据、模块布局或配置证明。
    internal_identities = set()
    for participant in facts.get("participants") or []:
        if participant.get("role") != "service":
            continue
        identity = str(participant.get("identity") or "").strip()
        if identity:
            internal_identities.update({identity, identity.rsplit(":", 1)[-1].rsplit(".", 1)[-1]})
    boundary_services = [item for item in services
                         if str(item.get("name") or "").strip() not in internal_identities]
    if not services or not boundary_services:
        errors.append("BUSINESS_CURRENT_SERVICE_LIFELINE_MISSING")
    for item in services:
        # 领域服务、控制器等内部类名不能冒充微服务生命线。
        if str(item.get("name") or "").strip() in internal_identities:
            errors.append(f"BUSINESS_INTERNAL_SERVICE_LIFELINE_FORBIDDEN: {item.get('name')}")
    resources = {fact["details"].get("resource_name"): fact["details"].get("resource_type")
                 for fact in facts.get("persistence_actions", [])}
    databases = [item for item in lifelines if str(item.get("kind") or "") == "database"]
    if "relational_table" in resources.values() and not databases:
        errors.append("BUSINESS_DATABASE_LIFELINE_MISSING")
    for item in lifelines:
        if str(item.get("kind") or "") == "storage":
            errors.append(f"BUSINESS_TABLE_LIFELINE_FORBIDDEN: {item.get('name')}")
    diagrams = [str(flow.get("diagram") or "")]
    presentation = flow.get("presentation") or {}
    if presentation:
        diagrams.append(str((presentation.get("overview") or {}).get("diagram") or ""))
        diagrams.extend(str(item.get("diagram") or "") for item in presentation.get("subflows") or [])
    requests = [match for diagram in diagrams for line in _diagram_statements(diagram)
                if (match := _DIAGRAM_MESSAGE.fullmatch(line)) and match[2] in {"->>", "->", "-)", "--)"}]
    for database in databases:
        alias = str(database.get("alias") or "")
        database_messages = [message[4] for message in requests if message[3] == alias]
        if not database_messages:
            errors.append(f"BUSINESS_DATABASE_LIFELINE_UNUSED: {database.get('name')}")
        elif not all(_BUSINESS_DATABASE_OBJECT.search(message) and (
                _PERSISTENCE_READ.search(message) or _PERSISTENCE_WRITE.search(message)) for message in database_messages):
            errors.append(f"BUSINESS_DATABASE_MESSAGE_UNDESCRIPTIVE: {database.get('name')}")
    # Kafka 等消息中间件必须在每条到达消息中写明具体 topic，不能只画
    # 一条无资源标识的“发送消息”连线。
    for item in lifelines:
        if str(item.get("kind") or "") != "middleware":
            continue
        alias = str(item.get("alias") or "")
        messages = [message[4] for message in requests if message[3] == alias]
        if not messages:
            errors.append(f"BUSINESS_MIDDLEWARE_LIFELINE_UNUSED: {item.get('name')}")
            continue
        if _KAFKA_LIFELINE.search(f"{item.get('name') or ''} {item.get('label') or ''}"):
            if not all(_KAFKA_TOPIC.search(message) for message in messages):
                errors.append(f"BUSINESS_KAFKA_TOPIC_MISSING: {item.get('name')}")
    # 每条资源型边界交互必须有资源标识、可读描述、动作和有效证据；字段映射到共享结构门禁。
    aliases = {str(item.get("alias") or ""): item for item in lifelines}
    for interaction in flow.get("interactions") or []:
        line = aliases.get(str(interaction.get("boundary") or ""), {})
        kind = str(line.get("kind") or "")
        if kind not in {"database", "middleware", "storage", "external"}:
            continue
        record = {"resource_id": interaction.get("resource_name"), "description": interaction.get("resource_label"),
                  "action": interaction.get("operation"), "evidence_ids": interaction.get("evidence_refs")}
        for problem in message_resource_problems(kind, record):
            errors.append(f"BUSINESS_{problem}: {interaction.get('interaction_id')}")
    for participant in facts.get("participants") or []:
        role = str(participant.get("role") or "")
        kinds = _REQUIRED_FACT_LIFELINE_ROLES.get(role)
        if not kinds:
            continue
        identity = str(participant.get("identity") or "").strip()
        if role == "storage":
            # 冻结资源身份是表/集合名，阅读生命线使用真实数据库身份。
            refs = set(participant.get("evidence_refs") or [])
            if (resources.get(identity, "relational_table") == "relational_table" and databases
                    and not any(refs.intersection(database.get("evidence_refs") or []) for database in databases)):
                errors.append(f"BUSINESS_DATABASE_EVIDENCE_MISSING: {identity}")
            continue
        if role == "middleware" and resources.get(identity) == "kv_namespace":
            # Redis key 同样由消息承载，不能当作中间件身份。
            continue
        item = declared.get(identity)
        if item is None:
            errors.append(f"BUSINESS_LIFELINE_MISSING: {role}:{identity}")
        elif str(item.get("kind") or "") not in kinds:
            errors.append(f"BUSINESS_LIFELINE_KIND_MISMATCH: {role}:{identity}")
    # facts 的静态分类可能把真实外部边界归为 service，或因适配器能力未展开。
    # 这类补充由 Agent 依据固定提交源码证明，名称、范围和哈希再由
    # _validate_business_sources 复核；不能因为 facts 漏报就折叠到入口服务。
    for item in lifelines:
        kind = str(item.get("kind") or "")
        if kind in {"middleware", "database", "external"} and not item.get("evidence_refs"):
            errors.append(f"BUSINESS_LIFELINE_EVIDENCE_REQUIRED: {kind}:{item.get('name')}")


def _business_activation_errors(flow, errors):
    """每张业务时序图中的所有声明参与者（含调用方 actor）都必须有激活块。"""
    diagrams = [str(flow.get("diagram") or "")]
    presentation = flow.get("presentation") or {}
    if presentation:
        diagrams.append(str((presentation.get("overview") or {}).get("diagram") or ""))
        diagrams.extend(str(item.get("diagram") or "") for item in presentation.get("subflows") or [])
    for diagram in diagrams:
        declared, activated = set(), set()
        for line in str(diagram).replace("\r\n", "\n").replace("\r", "\n").splitlines():
            declaration = _TECHNICAL_DECLARATION.match(line) or _PARTICIPANT_DECLARATION.match(line)
            if declaration:
                declared.add(declaration[1])
                continue
            activation = _ACTIVATION.match(line) or _ACTIVATION_SHORTHAND.match(line)
            if activation:
                activated.add(activation[1])
        for alias in sorted(declared - activated):
            errors.append(f"BUSINESS_LIFELINE_ACTIVATION_MISSING: {alias}")


def _business_gap_errors(flow, facts, errors):
    assessments = flow.get("gap_assessments") or []
    gaps = {gap["finding_id"]: gap for gap in facts["gaps"]}
    flattened = [finding_id for item in assessments for finding_id in item.get("finding_ids", [])]
    if len(flattened) != len(set(flattened)):
        errors.append("BUSINESS_GAP_ASSESSMENT_COVERAGE")
    if set(flattened) != set(gaps):
        errors.append("BUSINESS_GAP_ASSESSMENT_MISMATCH")
        errors.append("BUSINESS_GAP_ASSESSMENT_COVERAGE")
        return
    locations: dict[str, set[tuple[str, str, int, int]]] = {}
    for proof in facts["sources"]:
        locations.setdefault(proof["evidence_id"], set()).add((proof.get("source_id", "project"), proof["file"], proof["line"], proof["end_line"]))
    proofs = {proof["evidence_id"]: proof for proof in flow.get("sources") or []}
    fact_locations = {
        proof["evidence_id"]: (proof.get("source_id", "project"), proof["file"], proof["line"], proof["end_line"])
        for proof in facts.get("sources", [])
    }
    rows = [row for row in flow.get("matrix") or []
            if str(row.get("behavior") or "").strip() and str(row.get("result") or "").strip()
            and row.get("evidence_refs")]

    def row_covers_fact(row, fact):
        cited = [proofs[ref] for ref in row.get("evidence_refs", []) if ref in proofs]
        wanted = [fact_locations[ref] for ref in fact.get("evidence_refs", []) if ref in fact_locations]
        return bool(wanted) and all(any(
            proof.get("source_id", "project") == source_id and proof["file"] == file
            and proof["line"] <= line and proof["end_line"] >= end
            for proof in cited) for source_id, file, line, end in wanted)

    for assessment in assessments:
        member_ids = [finding_id for finding_id in assessment.get("finding_ids", []) if finding_id in gaps]
        member_gaps = [gaps[finding_id] for finding_id in member_ids]
        if assessment["conclusion"] == "unresolved":
            errors.append("BEHAVIOR_COVERAGE_INCOMPLETE")
        # boundary 只能解释尚未展开的外部或委托契约。持久化、控制、结果、
        # 状态和异常缺口仍是入口业务责任，不能用文字掩盖。
        if assessment["conclusion"] == "boundary":
            # 委托调用可能与入口写入或响应事实相邻，因此只有业务矩阵仍
            # 覆盖入口全部已知责任时，boundary 才有效，不受缺口来源影响。
            # 只要求入口可观察的结果和副作用被业务矩阵解释。内部调用
            # 的中间返回值由调用边界吸收，不能因为没有逐条写入阅读层而
            # 把一个合法的 boundary 误判为掩盖事实。
            required = [fact for array in ("persistence_actions", "effects")
                        for fact in facts.get(array, [])]
            required.extend(fact for fact in facts.get("outcomes", [])
                            if (fact.get("details") or {}).get("observed_by_entry"))
            if any(not any(row_covers_fact(row, fact) for row in rows) for fact in required):
                errors.append("BUSINESS_BOUNDARY_HIDES_REQUIRED_FACT")
        if any(token in assessment["explanation"] for token in _GAP_EXPLANATION_GENERIC):
            errors.append("BUSINESS_GAP_EXPLANATION_GENERIC")
        wanted = {location for gap in member_gaps for ref in gap.get("evidence_refs") or []
                  for location in locations.get(ref, ())}
        cited = [proofs[ref] for ref in assessment.get("evidence_refs") or [] if ref in proofs]
        covered = {location for location in wanted if any(
            proof.get("source_id", "project") == location[0] and proof["file"] == location[1]
            and proof["line"] <= location[2] and proof["end_line"] >= location[3]
            for proof in cited)}
        # 某些预算/入口级 gap 的 source ref 是稳定的逻辑标识，不是源码
        # proof；仍要求 assessment 至少绑定入口源码证据，避免任意文本
        # 关闭这类 gap。普通 gap 继续要求逐位置覆盖。
        if not wanted and member_gaps:
            registration_files = {
                str(item.get("file") or "").replace("\\", "/")
                for item in (facts.get("registration", {}).get("source_evidence") or [])
                if item.get("file")
            }
            if registration_files and not any(proof.get("source_id", "project") == "project" and proof["file"] in registration_files for proof in cited):
                errors.append("BUSINESS_GAP_EVIDENCE_UNRELATED")
        elif not wanted <= covered:
            errors.append("BUSINESS_GAP_EVIDENCE_UNRELATED")


def _primary_proof_matcher(flow, facts):
    # 允许自定义证据 ID 引用同一片段，整段注册或声明证据不能替代具体调用/分支位置。
    def location(proof):
        return (proof.get("source_id", "project"), str(proof["file"]).replace("\\", "/"),
                proof["line"], proof["end_line"], proof["declaration_id"])

    locations = {}
    for proof in facts.get("sources", []):
        locations.setdefault(proof["evidence_id"], set()).add(location(proof))
    aliases = {}
    for proof in [*facts.get("sources", []), *flow.get("sources", [])]:
        aliases.setdefault(location(proof), set()).add(proof["evidence_id"])

    def refs_for(fact):
        refs = fact.get("evidence_refs") or []
        if not refs:
            return set()
        return {refs[0]} | {alias for spot in locations.get(refs[0], ()) for alias in aliases[spot]}

    return refs_for


def _concrete_message(label, entry_names):
    return bool(_copy_shape(label)) and not any(pattern.fullmatch(shape)
        for shape in _entry_copy_shapes(label, entry_names)
        for pattern in (_BUSINESS_BOILERPLATE, _BUSINESS_PLACEHOLDER, _GENERIC_BRANCH_COPY))


def _branch_controls(statements, entry_names):
    # 每个消息只归入当前控制臂及其祖先，证据不会跳到另一个同名条件或相邻分支。
    controls, stack = [], []
    for line, refs in statements:
        if control := _DIAGRAM_CONTROL.fullmatch(line):
            keyword, label = control.groups()
            arm = {"keyword": keyword, "label": label or "", "refs": refs, "has_message": False, "has_action": False}
            controls.append(arm)
            if keyword in {"else", "and"} and stack:
                stack[-1] = arm
            else:
                stack.append(arm)
        elif line == "end" and stack:
            stack.pop()
        elif message := _DIAGRAM_MESSAGE.fullmatch(line):
            has_action = bool(refs) and "【子流程】" not in message[4] and _concrete_message(message[4], entry_names)
            for arm in stack:
                arm["has_message"] = True
                arm["has_action"] |= has_action
    return controls


def _business_branch_errors(flow, facts, reader_diagrams, entry_names, refs_for, errors):
    """冻结分支仍和分析层对账，业务分支另外要求在同一张阅读图和表中覆盖。"""
    reader = [(section, _branch_controls(statements, entry_names)) for section, statements in reader_diagrams]
    analysis = _branch_controls(_evidenced_statements(flow["diagram"]), entry_names) if flow.get("presentation") else []
    all_controls = analysis + [arm for _, controls in reader for arm in controls]
    significant = {condition for fact in facts.get("persistence_actions", []) for condition in fact.get("conditions", [])}
    significant.update(condition for fact in facts.get("effects", [])
                       if fact.get("type") in {"external_call_attempt", "task_submission"}
                       for condition in fact.get("conditions", []))

    def has_row(rows, refs):
        return any(refs.intersection(row.get("evidence_refs") or []) for row in rows)

    def concrete(arm):
        return (_concrete_message(arm["label"], entry_names)
                and _copy_shape(arm["label"]) not in {"其他", "其他条件", "other", "default"})

    rows = flow.get("matrix") or []
    for branch in facts.get("branches") or []:
        identifier = branch["fact_id"]
        if (branch.get("details") or {}).get("non_decision_connector") and identifier not in significant:
            continue
        refs = refs_for(branch)
        if not refs:
            continue
        candidates = [arm for arm in all_controls if refs & arm["refs"]]
        if not candidates:
            errors.append(f"BUSINESS_BRANCH_DIAGRAM_MISSING: {identifier}")
        elif not any(concrete(arm) for arm in candidates):
            errors.append(f"BUSINESS_BRANCH_CONDITION_PLACEHOLDER: {identifier}")
        elif not any(concrete(arm) and arm["has_action"] for arm in candidates):
            errors.append(f"BUSINESS_BRANCH_ACTION_RESULT_GENERIC: {identifier}")
        if not has_row(rows, refs):
            errors.append(f"BUSINESS_BRANCH_MATRIX_MISSING: {identifier}")
        if not has_row(_visible_rows(rows), refs):
            # 技术守卫由完整分析图承担，守卫内的已证实交互仍需在阅读图出现。
            continue
        candidates = [(section, arm) for section, controls in reader for arm in controls if refs & arm["refs"]]
        if not candidates:
            errors.append(f"BUSINESS_READER_BRANCH_DIAGRAM_MISSING: {identifier}")
        elif not any(concrete(arm) and arm["has_action"] for _, arm in candidates):
            errors.append(f"BUSINESS_READER_BRANCH_ACTION_RESULT_MISSING: {identifier}")
        elif not any(concrete(arm) and arm["has_action"] and has_row(_visible_rows(section.get("matrix")), refs)
                     for section, arm in candidates):
            errors.append(f"BUSINESS_READER_BRANCH_MATRIX_MISSING: {identifier}")


def _reader_interaction_errors(flow, facts, reader_diagrams, entry_names, refs_for, errors):
    """已证明的交互必须出现在阅读图的真实消息，证据摘要或参与者声明不能替代。"""
    messages = []
    targets, receipt_controls = set(), set()
    for _, statements in reader_diagrams:
        for arm in _branch_controls(statements, entry_names):
            if arm["has_action"] and _concrete_message(arm["label"], entry_names):
                receipt_controls.update(arm["refs"])
        declared = {match[1] for line, _ in statements if (match := _DIAGRAM_DECLARATION.fullmatch(line))}
        for line, refs in statements:
            if not refs:
                continue
            if message := _DIAGRAM_MESSAGE.fullmatch(line):
                sender, arrow, recipient, label = message.groups()
                if (sender in declared and recipient in declared and "【子流程】" not in label
                        and _concrete_message(label, entry_names)):
                    messages.append((sender, arrow, recipient, label, refs))
                    targets.update(refs)
            elif control := _DIAGRAM_CONTROL.fullmatch(line):
                if _concrete_message(control[2], entry_names):
                    targets.update(refs)
    lifelines = {lifeline["alias"]: lifeline for lifeline in flow.get("lifelines", [])}
    requests = [message for message in messages if message[1] in {"->>", "->", "-)", "--)"}]
    for fact in facts.get("persistence_actions", []):
        details = fact.get("details") or {}
        resource = str(details.get("resource_name") or "").strip()
        refs = refs_for(fact)
        if not resource or not refs:
            continue
        resource_token = re.compile(rf"(?<![\w./:\\-]){re.escape(resource)}(?![\w./:\\-])", re.ASCII)
        kinds = _PERSISTENCE_BOUNDARIES.get(details.get("resource_type"), {"database"})
        action = _PERSISTENCE_READ if details.get("operation") == "read" else _PERSISTENCE_WRITE
        if not any(refs & cited and lifelines.get(recipient, {}).get("kind") in kinds
                   and (resource_token.search(label.replace("<br/>", ""))
                        or resource_token.search(label.replace("<br/>", " ")))
                   and action.search(label)
                   for _, _, recipient, label, cited in requests):
            errors.append(f"BUSINESS_READER_PERSISTENCE_MISSING: {fact['fact_id']}:{resource}")
    for effect in facts.get("effects", []):
        refs = refs_for(effect)
        if not refs:
            continue
        if effect.get("type") == "external_call_attempt":
            system = (effect.get("details") or {}).get("system")
            if system and not any(refs & cited and sender != recipient
                                  and lifelines.get(recipient, {}).get("name") == system
                                  for sender, _, recipient, _, cited in requests):
                errors.append(f"BUSINESS_READER_EXTERNAL_CALL_MISSING: {effect['fact_id']}:{system}")
        elif effect.get("type") == "task_submission":
            # 适配器证明提交尝试；执行器的声明类型本身不能确定调度方式。
            if not (refs & receipt_controls or any(
                    refs & cited and lifelines.get(sender, {}).get("kind") == "service"
                    for sender, _, _, _, cited in requests)):
                errors.append(f"BUSINESS_READER_TASK_HANDOFF_MISSING: {effect['fact_id']}")
    background_proofs = {proof for fact in facts.get("outcomes", [])
                         if fact.get("phase") == "background" for proof in refs_for(fact)}
    entry_proofs = {proof for fact in facts.get("outcomes", [])
                    if (fact.get("details") or {}).get("observed_by_entry") for proof in refs_for(fact)}
    for _, arrow, recipient, _, cited in messages:
        if arrow in {"-->>", "-->"} and lifelines.get(recipient, {}).get("kind") == "caller":
            for proof in sorted(cited & (background_proofs - entry_proofs)):
                errors.append(f"BUSINESS_READER_BACKGROUND_RESULT_AS_RESPONSE: {proof}")
    outcomes = {ref for _, _, _, _, refs in messages for ref in refs}
    for assessment in flow.get("gap_assessments", []):
        delegation = assessment.get("delegation") or {}
        if not delegation:
            continue
        findings = ",".join(assessment["finding_ids"])
        if missing := set(delegation.get("target_refs", [])) - targets:
            errors.append(f"BUSINESS_READER_DELEGATION_TARGET_MISSING: {findings} {','.join(sorted(missing))}")
        if outcomes.isdisjoint(delegation.get("outcome_refs", [])):
            errors.append(f"BUSINESS_READER_DELEGATION_OUTCOME_MISSING: {findings}")


def _business_source_errors(flow, errors):
    seen = set()
    for proof in flow.get("sources") or []:
        file = str(proof.get("file") or "").replace("\\", "/")
        if not file or file.startswith("/") or re.match(r"^[A-Za-z]:", file) or ".." in Path(file).parts:
            errors.append("BUSINESS_SOURCE_PATH_UNSAFE: " + file)
        identifier = str(proof.get("evidence_id"))
        if identifier in seen:
            errors.append("BUSINESS_SOURCE_ID_DUPLICATE: " + identifier)
        seen.add(identifier)
        if proof.get("line", 1) > proof.get("end_line", 1):
            errors.append("BUSINESS_SOURCE_RANGE_INVALID: " + file)


def _business_references(flow):
    references = set()
    for row in flow.get("matrix") or []:
        references.update(row.get("evidence_refs") or [])
    for lifeline in flow.get("lifelines") or []:
        references.update(lifeline.get("evidence_refs") or [])
    presentation = flow.get("presentation") or {}
    for section in [presentation.get("overview") or {}] + list(presentation.get("subflows") or []):
        references.update(section.get("evidence_refs") or [])
        for row in section.get("matrix") or []:
            references.update(row.get("evidence_refs") or [])
    for assessment in flow.get("gap_assessments") or []:
        references.update(assessment.get("evidence_refs") or [])
    return references


def validate_lifeline_labels(analyses):
    """同一真实组件在全部入口必须使用同一个业务标签。"""
    labels: dict[str, str] = {}
    for analysis in analyses.values():
        flow = (analysis or {}).get("business_flow") or {}
        for item in flow.get("lifelines") or []:
            if not item.get("label"):
                continue
            key = f"{item.get('kind')}:{item.get('name')}"
            if labels.get(key, item["label"]) != item["label"]:
                return [f"BUSINESS_LIFELINE_LABEL_CONFLICT: {key}"]
            labels[key] = item["label"]
    return []


_READER_MESSAGE = re.compile(r"(\w+)\s*(-->>|->>|-->|->|--\)|-\))([+-]?)\s*(\w+)\s*:\s*.*")
_READER_REQUESTS = {"->>", "->", "-)", "--)"}


def _reader_activation_order_errors(diagram, callers):
    """阅读层：调用方可在首条消息前预激活；其余 activate 必须紧跟发起它的请求消息。

    公共时序校验已按新契约允许顶部预激活，阅读层保留更窄的可读性门禁：
    技术参与者（服务/数据库等）的激活条必须落在请求之后，调用方 actor 的
    顶部预激活不受影响。
    """
    lines = [line.strip() for line in str(diagram).splitlines()
             if line.strip() and not line.strip().startswith("%%")]
    errors, seen_message = [], False
    for index, line in enumerate(lines):
        if match := re.fullmatch(r"(activate|deactivate)\s+(\w+)", line):
            action, alias = match.groups()
            if action != "activate":
                continue
            if not seen_message and alias in callers:
                continue  # 调用方在首条消息前的顶部预激活是合法的。
            previous = _READER_MESSAGE.fullmatch(lines[index - 1]) if index else None
            if (not previous or previous[2] not in _READER_REQUESTS
                    or previous[3] or previous[4] != alias):
                errors.append(f"activation must follow its request: {alias}")
        elif match := _READER_MESSAGE.fullmatch(line):
            sender, arrow, change, receiver = match.groups()
            seen_message = True
            if change == "+" and arrow not in _READER_REQUESTS:
                errors.append(f"activation must follow its request: {receiver}")
    return errors


def _reader_quality_errors(flow, facts, reader_diagrams, refs_for, errors):
    """按证据区分技术旁路和入口终止，保留完整分析的事实。"""
    business_proofs = {ref for row in _visible_rows(flow.get("matrix")) for ref in row["evidence_refs"]}
    substantial = set()
    phase_refs = {"background": set(), "entry": set()}
    for array in ("effects", "outcomes", "persistence_actions", "calls", "branches"):
        for fact in facts.get(array, []):
            refs = refs_for(fact)
            if array in {"effects", "outcomes", "persistence_actions"}:
                substantial.update(refs)
            if fact.get("phase") in phase_refs:
                phase_refs[fact["phase"]].update(refs)
    background_only = phase_refs["background"] - phase_refs["entry"]
    technical = {ref for row in flow.get("matrix", []) if row.get("visibility") == "technical"
                 for ref in row["evidence_refs"]} - business_proofs - substantial
    terminal = set()
    for fact in facts.get("outcomes", []):
        details = fact.get("details") or {}
        if (fact.get("phase") == "entry" and details.get("observed_by_entry") and not details.get("possible_handlers")
                and fact.get("type") in {"entry_response", "raise", "throw"}):
            terminal.update(refs_for(fact))
    callers = {item["alias"] for item in flow["lifelines"] if item.get("kind") == "caller"}
    for section, statements in reader_diagrams:
        view = section.get("id", "overview")
        for error in _reader_activation_order_errors(_labelled_arms(section["diagram"]), callers):
            errors.append(f"BUSINESS_READER_ACTIVATION_ORDER: {view}: {error}")
        _reader_termination_errors(statements, callers, terminal, background_only, view, errors)
        self_steps = []
        cross_service = False
        for line, refs in statements:
            if not (message := _DIAGRAM_MESSAGE.fullmatch(line)):
                continue
            sender, _, receiver, _ = message.groups()
            if sender == receiver:
                internal_only = bool(refs) and refs <= technical
                self_steps.append(internal_only)
                if internal_only:
                    errors.append(f"BUSINESS_READER_TECHNICAL_STEP: {view}: {','.join(sorted(refs))}")
            elif sender not in callers and receiver not in callers:
                cross_service = True
        if (section.get("id") and self_steps and all(self_steps)
                and not _visible_rows(section.get("matrix")) and not cross_service):
            errors.append(f"BUSINESS_READER_TECHNICAL_SUBFLOW: {view}")


def _reader_termination_errors(statements, callers, terminal, background_only, view, errors):
    """同一路径不能在已证实的入口回包后再执行同步业务。"""
    arms = {}
    exits = []
    parallel_depth = 0
    blocks = []
    for position, (line, refs) in enumerate(statements):
        if control := _DIAGRAM_CONTROL.fullmatch(line):
            keyword = control[1]
            if keyword in {"alt", "opt", "par", "loop"}:
                blocks.append((keyword, position))
                parallel_depth += keyword == "par"
                if keyword in {"alt", "opt"}:
                    arms[position] = 0
            elif keyword == "else" and blocks and blocks[-1][0] == "alt":
                arms[blocks[-1][1]] += 1
        elif line == "end" and blocks:
            keyword, start = blocks.pop()
            parallel_depth -= keyword == "par"
            arms.pop(start, None)
        elif not parallel_depth and (message := _DIAGRAM_MESSAGE.fullmatch(line)):
            _, arrow, receiver, _ = message.groups()
            # 未证明两个独立控制块的条件关系时，仅比较同一分支以及祖先路径。
            if (arrow not in {"-)", "--)"} and not (refs and refs <= background_only)
                    and any(arms.items() <= exit_path.items() or exit_path.items() <= arms.items() for exit_path in exits)):
                errors.append(f"BUSINESS_READER_ACTION_AFTER_EXIT: {view}")
                break
            if arrow in {"-->>", "-->"} and receiver in callers and refs & terminal:
                exits.append(arms.copy())


def validate_business_flow(analysis, facts, *, reading_policy=False):
    """阅读层业务表达：证据绑定、生命线身份、gap 对账和业务文案。"""
    flow = analysis["business_flow"]
    errors: list[str] = []
    _business_source_errors(flow, errors)
    _business_lifeline_errors(flow, errors)
    _business_lifeline_completeness(flow, facts, errors)
    _business_activation_errors(flow, errors)
    _business_gap_errors(flow, facts, errors)
    from .delegation import delegation_errors
    errors.extend(delegation_errors(flow, facts))
    entry_names = {_copy_shape(flow.get("title")), _copy_shape((facts.get("registration") or {}).get("business_name"))}
    reader_diagrams = [(section, list(_evidenced_statements(section["diagram"]))) for section in _reader_sections(flow)]
    refs_for = _primary_proof_matcher(flow, facts)
    _business_branch_errors(flow, facts, reader_diagrams, entry_names, refs_for, errors)
    _reader_interaction_errors(flow, facts, reader_diagrams, entry_names, refs_for, errors)
    if reading_policy:
        _reader_quality_errors(flow, facts, reader_diagrams, refs_for, errors)
    _business_copy_errors(flow, analysis["review"], entry_names, errors)
    # 长入口必须同时提供可读总览/子流程分配；短入口保持单张完整图，
    # 不因为展示规则机械拆分。
    from .presentation import diagram_metrics
    metrics = diagram_metrics(str(flow.get("diagram") or ""))
    presentation = flow.get("presentation") or {}
    if (metrics["participants"] > 6 or metrics["messages"] > 20
            or metrics["branches"] > 6 or metrics["score"] > 32) and not presentation:
        errors.append("PRESENTATION_REQUIRED_FOR_COMPLEX_FLOW")
    known_refs = {proof["evidence_id"] for proof in flow.get("sources") or []} | {
        proof["evidence_id"] for proof in facts["sources"]}
    outcome_refs = set(analysis["review"]["outcome"].get("evidence_refs") or [])
    all_rows = flow.get("matrix") or []
    # 阅读层只显示业务分支；业务表不承载最终结果行时，结果证据仍可由
    # 分析层的技术/完成行证明。至少一条结果行始终必须存在。
    business_rows = _visible_rows(all_rows)
    rows_with_results = [row for row in business_rows
                         if str(row.get("result") or "").strip() and row.get("evidence_refs")]
    matrix_result_refs = {ref for row in rows_with_results for ref in row.get("evidence_refs", [])}
    if not rows_with_results or (outcome_refs and matrix_result_refs.isdisjoint(outcome_refs)):
        # 业务表可能只保留分支条件而不重复最终结果行；结果证据仍可来自
        # 分析层的技术/完成行，但缺少任何结果行时继续阻断。
        rows_with_results = [row for row in all_rows
                             if str(row.get("result") or "").strip() and row.get("evidence_refs")]
        matrix_result_refs = {ref for row in rows_with_results for ref in row.get("evidence_refs", [])}
    if flow.get("unknowns") or not outcome_refs or not outcome_refs <= known_refs or not rows_with_results:
        errors.append("BEHAVIOR_COVERAGE_INCOMPLETE")
    if outcome_refs and matrix_result_refs.isdisjoint(outcome_refs):
        errors.append("BUSINESS_OUTCOME_EVIDENCE_UNRELATED")
    known = {proof["evidence_id"] for proof in flow.get("sources") or []} | {proof["evidence_id"] for proof in facts["sources"]}
    # 完整分析图始终校验；阅读层各图另有自己的证据与结构检查。
    sections = [("业务总览", flow.get("diagram") or "")]
    presentation = flow.get("presentation") or {}
    if presentation:
        sections.append(("阅读总览", presentation["overview"]["diagram"]))
        sections += [(f"子流程 {child['id']}", child["diagram"]) for child in presentation["subflows"]]
        try:
            errors.extend(validate_presentation(flow))
        except (KeyError, TypeError, ValueError):
            errors.append("PRESENTATION_CONTRACT_INVALID")
    for label, diagram in sections:
        _business_diagram_errors(label, diagram, known, entry_names, errors)
    references = _business_references(flow) | {ref for item in analysis["review"].values() for ref in item["evidence_refs"]}
    if not references <= known:
        errors.append("ANALYSIS_REFERENCE_OUT_OF_SCOPE")
    return sorted(set(errors))


def validate_no_critical_unresolved(facts):
    return [f'CRITICAL_UNRESOLVED: {g["finding_id"]}:{g["code"]}' for g in facts["gaps"] if g["critical"]]


def validate_entry_analysis(value, facts, *, reading_policy=False, sources_hash=None):
    errors = validate_schema(BIZ_FLOW_ENTRY_ANALYSIS_SCHEMA, value)
    if errors:
        return errors
    for key in ("entry_id", "source_fingerprint"):
        if value[key] != facts[key]:
            errors.append("ENTRY_EVIDENCE_MISMATCH: " + key)
    if value["facts_hash"] != digest(facts):
        errors.append("FACTS_HASH_MISMATCH")
    if sources_hash is not None:
        if value.get("sources_hash") != sources_hash:
            errors.append("ANALYSIS_SOURCES_HASH_MISMATCH")
        flow = value.get("business_flow")
        if not flow:
            return sorted(set(errors + ["BUSINESS_FLOW_INTERACTION_COVERAGE_REQUIRED"]))
        if any(not proof.get("source_id") for proof in flow.get("sources", [])):
            errors.append("BUSINESS_SOURCE_IDENTITY_REQUIRED")
        # 静态事实仍为只读线索；实际交互由分析结果提供并对账到阅读图。
        from .interactions import validate_interaction_coverage
        errors.extend(validate_interaction_coverage(value, facts))
    errors.extend(validate_resolutions(value.get("resolutions", []), facts))
    if value.get("business_flow"):
        # 阅读层模式不修改冻结事实：关键 gap 由逐项对账结论关闭，不能用注解覆盖。
        errors.extend(validate_business_flow(value, facts, reading_policy=reading_policy))
        return sorted(set(errors))
    errors.extend(validate_no_critical_unresolved(facts))
    if not facts["coverage"]["complete"] or not facts["outcomes"]:
        errors.append("BEHAVIOR_COVERAGE_INCOMPLETE")
    targets = {f["fact_id"]: f["evidence_refs"] for array in FACT_ARRAYS for f in facts[array]}
    proof_ids = {s["evidence_id"] for s in facts["sources"]}
    for participant in facts["participants"]:
        targets[participant["participant_id"]] = participant["evidence_refs"]
    known = proof_ids | set(targets)
    annotations = value["annotations"]
    if len({a["target_id"] for a in annotations}) != len(annotations) or {a["target_id"] for a in annotations} != set(targets):
        errors.append("ANNOTATION_COVERAGE_MISMATCH")
    for item in [*annotations, *value["review"].values()]:
        refs = set(item["evidence_refs"])
        if not refs <= known:
            errors.append("ANALYSIS_REFERENCE_OUT_OF_SCOPE")
        if "target_id" in item:
            target = item["target_id"]
            if target in targets and not refs.intersection({target, *targets[target]}):
                errors.append("ANNOTATION_EVIDENCE_UNRELATED: " + target)
        if item["text"].strip() in {"成功", "业务对象", "数据库", "处理数据", "代码中未确认", "待确认"}:
            errors.append("ANALYSIS_PLACEHOLDER")
    return sorted(set(errors))


def validate_resolutions(resolutions, facts):
    """A resolution explains an adapter-proven fact; it cannot waive unknown IO."""
    from .supplement import fact_path
    items = {f["fact_id"]: f for array in FACT_ARRAYS for f in facts[array]}
    proofs = {p["evidence_id"]: p for p in facts["sources"]}
    seen, errors = set(), []
    for value in resolutions:
        code, _, target_id = value["finding"].partition("|")
        target = items.get(target_id)
        if target is None or value["finding"] in seen:
            errors.append("RESOLUTION_FINDING_INVALID: " + value["finding"])
            continue
        seen.add(value["finding"])
        if (value["path"] != fact_path(facts, target_id)
                or value["controls"] != [facts["entry_id"], *target["conditions"]]
                or any(proofs.get(p["evidence_id"]) != p for p in value["evidence"])
                or not set(target["evidence_refs"]) <= {p["evidence_id"] for p in value["evidence"]}
                or value["unknowns"]):
            errors.append("RESOLUTION_EVIDENCE_INVALID: " + value["finding"])
        expected = None
        if target["type"] == "normal_completion" and target["phase"] == "entry":
            expected = ("OUTCOME_UNRESOLVED", "normal_completion")
        elif target["type"] in {"short_circuit", "ternary_expression"}:
            expected = ("BRANCH_LINE_UNRESOLVED", "non_business_decision")
        elif target["type"] in {"pure_or_memory", "pure_path_construction"} or any(
                effect["type"] == "task_submission" and effect["details"].get("task_call") == target_id for effect in facts["effects"]):
            expected = ("PERSISTENCE_OBJECT_UNRESOLVED", "non_persistence")
        if expected != (code, value["classification"]):
            errors.append("RESOLUTION_NOT_PROVEN: " + value["finding"])
    return errors


def validate_evidence_request(request, manifest, task, facts):
    errors = validate_schema(BIZ_FLOW_EVIDENCE_REQUEST_SCHEMA, request)
    if errors:
        return errors
    expected = {"run_id": manifest["run_id"], "task_id": task["task_id"], "entry_id": task["entry_id"],
                "source_fingerprint": manifest["source_fingerprint"], "facts_hash": digest(facts)}
    for key, value in expected.items():
        if request[key] != value:
            errors.append("REQUEST_BINDING_MISMATCH: " + key)
    gaps = {g["finding_id"]: g for g in facts["gaps"]}
    fact_ids = {f["fact_id"] for array in FACT_ARRAYS for f in facts[array]}
    sources = {s["evidence_id"]: s for s in facts["sources"]}
    finding = gaps.get(request["finding_id"])
    if request["finding_id"] is not None and finding is None:
        errors.append("REQUEST_FINDING_UNKNOWN")
    if request["target_id"] not in gaps and request["target_id"] not in fact_ids:
        errors.append("REQUEST_TARGET_UNKNOWN")
    if any(sources.get(p["evidence_id"]) != p for p in request["sources"]):
        errors.append("REQUEST_SOURCE_PROOF_MISMATCH")
    if not set(request["path"]) <= fact_ids:
        errors.append("REQUEST_PATH_UNREACHABLE")
    if finding:
        if finding.get("disposition", "agent_assessable") != "fact_rebuild_required":
            errors.append("REQUEST_DISPOSITION_UNSUPPORTED")
        target = next((f for array in FACT_ARRAYS for f in facts[array] if f["fact_id"] == request["target_id"]), None)
        if target is None or (finding["target_id"] != target["context_id"] and target["fact_id"] not in finding["controls"]):
            errors.append("REQUEST_FINDING_UNRELATED")
        if target and request["controls"] != target["conditions"]:
            errors.append("REQUEST_CONTROLS_MISMATCH")
    # A source location proves identity, not a semantic claim. Every supported
    # request must change canonical output through its registered source adapter.
    return sorted(set(errors))


DOCUMENT_BODY_DIGEST_VERSION = 2


def document_body_digest(markdown):
    """模块文档的正文摘要：忽略 HTML 及 Mermaid 围栏内已知机器注释。

    变更核对用它判断"文档是否真的发生变化"：证据注释、<!-- devflow:... --> 指令、
    纯格式或行号变化都不影响正文摘要，只有读者可见的文字变化才算变化。
    """
    body = re.sub(r"(?s)<!--.*?-->", "", str(markdown))
    machine_comment = re.compile(r"%%\s*(?:(?:evidence|interaction|subflow):[^\r\n]+|devflow:readable|devflow:activation-headroom layers=\d+)")
    fence, mermaid = "", False
    lines = []
    for line in body.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        match = re.fullmatch(r" {0,3}(`{3,}|~{3,})(.*)", line)
        if match and not fence:
            fence, info = match.groups()
            mermaid = info.strip().lower() == "mermaid"
        elif match and match[1][0] == fence[0] and len(match[1]) >= len(fence) and not match[2].strip():
            fence, mermaid = "", False
        elif mermaid and machine_comment.fullmatch(line.strip()):
            continue
        normalized = re.sub(r"\s+", " ", line).strip()
        if normalized:
            lines.append(normalized)
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def validate_markdown_structure(markdown, analyses, facts):
    from .documents import render_entry
    import re
    if "<!-- devflow:entry-directory -->" in markdown:
        return ["MODULE_INVENTORY_BELONGS_IN_OVERVIEW"]
    # 入口 Markdown 内嵌 Mermaid 时序图和业务矩阵；模块骨架不得复制总览清单。
    matches = list(re.finditer(r"^<!-- biz-flow-entry: (.+) -->\s*$", markdown, re.M))
    if len(matches) != len(analyses) or {m[1] for m in matches} != set(analyses):
        return ["MARKDOWN_ENTRY_OWNERSHIP_MISMATCH"]
    errors = []
    for i, match in enumerate(matches):
        entry_id = match[1]
        section = markdown[match.start():matches[i + 1].start() if i + 1 < len(matches) else len(markdown)].strip()
        if section != render_entry(facts[entry_id], analyses[entry_id], validate_diagram=False).strip():
            errors.append("CANONICAL_FLOW_ASSET_MISMATCH: " + entry_id)
    return errors
