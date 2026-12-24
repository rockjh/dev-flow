"""独立 E2E 项目对已验收业务文档的引用。"""

from pathlib import Path

from ...biz_flow_doc_generator import workspace
from ...core.errors import DevflowError, ExitCode
from ...core.qa_workspace import local_path
from .discovery import DocumentDiscovery


Link = tuple[dict, dict[Path, bytes]]


def arguments(parser):
    parser.add_argument("--biz-flow-project", type=Path, help="包含已验收业务文档的测试仓")
    parser.add_argument("--biz-flow-service", help="测试仓已提交映射中的服务")


def read(project: Path, service: str) -> Link:
    project = local_path(project)
    binding, documents, mapping = workspace.read_accepted(project, service)
    root = Path(binding["primary_docs_root"])
    materials = {root / name: documents[name] for name in sorted({module["file"] for module in mapping["modules"]})}
    return {"project": str(project), "service": service, **binding}, materials


def recheck(expected: dict) -> Link:
    if isinstance(expected, dict) and isinstance(expected.get("project"), str) and isinstance(expected.get("service"), str):
        current = read(Path(expected["project"]), expected["service"])
        if current[0] == expected:
            return current
    raise DevflowError("BIZ_FLOW_UNACCEPTED", "验收绑定已变化，请重新核对并生成 E2E 场景", ExitCode.GATE_FAILED)


def discovery(link: Link) -> DocumentDiscovery:
    return DocumentDiscovery(tuple(link[1]), (Path(link[0]["primary_docs_root"]),))
