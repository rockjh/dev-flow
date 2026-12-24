"""构建不联系业务环境的合成 E2E 工件。"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import yaml

from toolkit.python_api_test_generator.api_render import operation_name, render_api


FIXTURE = Path(__file__).parent
SERVICES = {"order_service": "order", "payment_service": "payment"}
SCENARIO = "ORDER_PAYMENT_E2E"


def _dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(value, allow_unicode=True, sort_keys=False), encoding="utf-8", newline="\n")


def build_project(root, qa=None, *, layout="legacy"):
    root.mkdir(parents=True, exist_ok=True)
    qa = qa if qa is not None else root / "qa"
    evidence_files = ("design.md", "order.py", "payment.py", "order.openapi.json", "payment.openapi.json")
    for name in evidence_files:
        (root / name).write_text((FIXTURE / name).read_text(encoding="utf-8"), encoding="utf-8", newline="\n")

    def git(*args):
        env = {**os.environ, "GIT_AUTHOR_DATE": "2000-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2000-01-01T00:00:00Z"}
        return subprocess.run(["git", "-C", str(root), "-c", "core.autocrlf=false", *args],
                              check=True, capture_output=True, text=True, env=env).stdout.strip()

    git("init", "-q", "--object-format=sha1")
    git("add", "--", *evidence_files)
    git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false", "commit", "-qm", "Synthetic E2E evidence")
    commit = git("rev-parse", "HEAD")
    fixture = yaml.safe_load((FIXTURE / "scenario.yaml").read_text(encoding="utf-8"))
    spec = fixture["scenarios"][0]
    if layout == "workspace":
        spec["meta"]["primary_service"] = "order_service"
    repositories = {service: {"root": str(root), "commit": commit} for service in SERVICES}
    relative_root = Path(os.path.relpath(root, qa)).as_posix()
    spec["source"]["repositories"] = {service: {"root": relative_root, "commit": commit} for service in SERVICES}
    for service, prefix in SERVICES.items():
        path = qa / "contracts" / service / "openapi.json"
        path.parent.mkdir(parents=True)
        shutil.copyfile(root / f"{prefix}.openapi.json", path)
        protocol = json.loads(path.read_bytes())
        endpoints = []
        for route, methods in protocol["paths"].items():
            for method, operation in methods.items():
                if method == "parameters":
                    continue
                operation_id = operation["operationId"]
                endpoint = {"id": f"{method.upper()} {route}", "operation_id": operation_id, "method": method.upper(), "path": route,
                            "case_ids": [step["case_id"] for step in spec["steps"] if step["service"] == service and step["operation"] == operation_id]}
                wrapper = f"api/{service}/api.py" if layout == "workspace" else f"services/{service}/operations/api.py"
                endpoint["python"] = {"file": wrapper, "function": operation_name(endpoint)}
                endpoints.append(endpoint)
        path = qa / wrapper
        path.parent.mkdir(parents=True)
        path.write_text(render_api(service, endpoints), encoding="utf-8", newline="\n")
        _dump(qa / "contracts" / service / "operations" / "endpoints.yaml", {"endpoints": endpoints})
    source = root / "scenario.yaml"
    _dump(source, fixture)
    return qa, source, fixture, repositories
