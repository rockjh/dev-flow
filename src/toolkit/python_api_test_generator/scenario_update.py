"""按稳定场景身份核对并清理候选目录中的旧工件。"""
from __future__ import annotations

import stat
from pathlib import Path

from . import baseline as base
from .e2e_generation import DEFINITION, _metadata, _require, _strict_yaml, _unique
from .scenario_assets import LEGACY_DATA, asset_refs


def _old_scenarios(root, existing, *, workspace):
    old = {}
    layout = "workspace" if workspace else "legacy"
    for relative in existing:
        parts = relative.split("/")
        if parts[0] != "scenarios" or parts[-1] != DEFINITION:
            continue
        _require(len(parts) == (4 if workspace else 3), f"旧场景目录布局不符：{relative}")
        path = base.checked_path(root, base._relative(relative))
        definition = _strict_yaml(path)
        _require(path.is_file() and base._hash(path.read_bytes()) == existing[relative],
                 f"旧场景定义未被封印证明：{relative}")
        _require(isinstance(definition, dict), f"旧场景定义无效：{relative}")
        owner = parts[1] if workspace else None
        _metadata(definition, layout, directory=parts[-2], service=owner)
        old["/".join(parts[1:-1])] = definition
    _unique(old.values(), layout)
    return {name: definition["meta"] for name, definition in old.items()}


def _selected_id(old, expected, selector):
    _require(len(expected) == 1 and set(expected) <= old.keys(), "场景选择缺少唯一的旧封印定义")
    meta = old[next(iter(expected))]
    _require(selector in {meta["name"], meta["id"]}, "场景选择与旧场景身份不一致")
    return meta["id"]


def scenario_selector(original_qa, existing, expected, selector, *, workspace):
    """沿用旧名称选中的稳定 ID，使已登记场景改名后仍可更新。"""
    if selector is None or not expected:
        return selector
    return _selected_id(_old_scenarios(original_qa, existing, workspace=workspace), expected, selector)


def _retired_files(candidate, existing, key, meta, *, workspace):
    parent = f"scenarios/{key}"
    if workspace:
        refs = asset_refs(meta["primary_service"], meta["name"])
        expected = {refs[field] for field in ("definition_ref", "data_ref", "diagram_ref", "path")}
    else:
        expected = {f"{parent}/{name}" for name in (DEFINITION, LEGACY_DATA, "业务流程图.md", f"test_{meta['name']}.py")}
    sealed = {path for path in existing if path.startswith(parent + "/")}
    directory = base.checked_path(candidate, base._relative(parent))
    _require(sealed == expected and directory.is_dir()
             and {path.relative_to(candidate).as_posix() for path in directory.iterdir()} == expected,
             f"旧场景目录含未知资产或缺少已封印文件：{key}")
    for relative in sorted(expected):
        file = base.checked_path(candidate, base._relative(relative))
        info = file.lstat()
        _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                 and base._hash(file.read_bytes()) == existing[relative], f"旧场景文件已修改或未被封印证明：{relative}")
    return directory, expected


def reconcile_scenario_update(candidate, existing, expected, rows, *, original_qa, workspace,
                              selector=None, primary_service=None, prepare=False):
    """核对候选中本次规格的场景身份，返回重命名、删除和已解决的过期键。"""
    original_qa = base.checked_path(Path(original_qa).parent, original_qa)
    candidate = base.checked_path(original_qa.parent, candidate)
    _require(candidate.name == "qa" and candidate.parent.parent == original_qa.parent / ".dsh-tmp"
             and candidate.parent.name.startswith("python-api-")
             and base._RUN.fullmatch(candidate.parent.name.removeprefix("python-api-"))
             and candidate != original_qa, "场景删除只允许在独立候选中准备")
    old = _old_scenarios(original_qa, existing, workspace=workspace)
    expected = set(expected)
    _require(expected <= old.keys(), "待更新场景缺少已封印的定义")
    if workspace and primary_service is not None:
        _require(all(old[key]["primary_service"] == primary_service for key in expected), "旧场景不属于所选主服务")
    if selector is not None and expected:
        _selected_id(old, expected, selector)

    keys_by_id = {(item.get("primary_service") if workspace else None, item["id"]): key for key, item in old.items()}
    layout = "workspace" if workspace else "legacy"
    names = set()
    selected_ids = set()
    renamed = {}
    for row in rows:
        owner = row["primary_service"] if workspace else None
        key = f"{owner}/{row['name']}" if workspace else row["name"]
        identity = owner, row["id"]
        prior = keys_by_id.get(identity)
        _require(key not in names and identity not in selected_ids, f"候选场景身份重复：{key}")
        _require(not workspace or primary_service is None or owner == primary_service, f"候选场景不属于所选主服务：{key}")
        _require(selector is None or selector in {row["name"], row["id"]} or prior in expected,
                 f"候选场景不匹配所选身份：{key}")
        _require(key not in old or prior == key, f"候选场景重用了其他稳定 ID 的目录：{key}")
        if prior is not None and key != prior:
            _require(prior in expected, f"候选场景与未选中的旧场景身份冲突：{prior}")
            renamed[prior] = key
        definition = _strict_yaml(base.checked_path(candidate, base._relative(f"scenarios/{key}/{DEFINITION}")))
        _require(isinstance(definition, dict), f"候选场景定义无效：{key}")
        _metadata(definition, layout, directory=row["name"], service=owner)
        _require(definition["meta"]["id"] == row["id"], f"候选场景定义与生成结果不符：{key}")
        names.add(key)
        selected_ids.add(identity)

    retired = expected - names
    _require(not retired or prepare, "删除或改名旧场景需要先准备候选")
    directories = [_retired_files(candidate, existing, key, old[key], workspace=workspace) for key in sorted(retired)]
    removed_files = sorted(relative for _, paths in directories for relative in paths)
    # 全部退役目录经核对后才修改候选，正式目录由发布事务处理。
    for directory, paths in directories:
        for relative in sorted(paths):
            base.checked_path(candidate, base._relative(relative)).unlink()
        directory.rmdir()
        if workspace and not any(directory.parent.iterdir()):
            directory.parent.rmdir()
    root = base.checked_path(candidate, "scenarios")
    if retired and root.is_dir() and not any(root.iterdir()):
        root.rmdir()
    return {"names": names, "removed_files": removed_files, "renamed": renamed,
            "removed": retired - renamed.keys(), "resolved_stale": names | retired}
