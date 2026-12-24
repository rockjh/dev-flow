"""Analysis facts for domain tests.

`fixtures/recorded-facts.json` holds real output of the language adapter that was
removed when the local analysis layer was dropped; the production flow now receives
the same shapes from a host sub-agent. Tests replay those recorded facts.
"""
import json
from dataclasses import replace
from pathlib import Path

from toolkit.sequence_diagram_generator.models import FlowModel, ScopeAnalysis
from toolkit.sequence_diagram_generator.repository import from_dict

RECORDED = json.loads((Path(__file__).parent / "fixtures" / "recorded-facts.json").read_text(encoding="utf-8"))


def entry(key="branch"):
    return RECORDED[key]["entry"]


def source(key="branch"):
    return RECORDED[key]["source"]


def write_sources(root, keys=("branch",)):
    for key in keys:
        (root / RECORDED[key]["path"]).write_text(RECORDED[key]["source"], encoding="utf-8")


def scope(key="branch", name=None):
    value = from_dict(ScopeAnalysis, RECORDED[key]["scope"])
    return replace(value, scope=replace(value.scope, entry_id=name or RECORDED[key]["entry"]))


def linear_scope(name=None):
    return scope("linear", name)


def branch_scope(name=None):
    return scope("branch", name)


def loop_scope(name=None):
    return scope("loop", name)


def nested_scope(name=None):
    return scope("inline", name)


def resume_scope(name=None):
    return scope("resume", name)


def model(*scopes, fingerprint="fixture-source-fingerprint"):
    return FlowModel(tuple(scopes) or (branch_scope(),), fingerprint)
