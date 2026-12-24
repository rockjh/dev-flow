from __future__ import annotations

import os
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from toolkit.core.artifacts import DOMAIN_SKILL_VERSIONS, io_path, require_version_file, write_json, write_version_file
from toolkit.core.errors import DevflowError
from toolkit.core import qa_workspace
from toolkit.core.redaction import redact
from toolkit.core.schema import CONFIG_SCHEMA, validate_schema


class CoreContractTests(unittest.TestCase):
    def test_git_cache_reuses_only_fixed_objects_within_one_command(self) -> None:
        calls = []

        def read():
            calls.append(len(calls))
            return str(len(calls)).encode()

        sha = "a" * 40
        with qa_workspace.command_context():
            for _ in range(2):
                qa_workspace.cached_git_read(".", ("cat-file", "blob", sha), read)
                qa_workspace.cached_git_read(".", ("rev-parse", "--verify", "--end-of-options", "HEAD^{commit}"), read)
                qa_workspace.cached_git_read(".", ("status", "--porcelain=v2"), read)
            self.assertEqual(5, len(calls))
        qa_workspace.cached_git_read(".", ("cat-file", "blob", sha), read)
        self.assertEqual(6, len(calls))

    def test_reused_command_context_reuses_fixed_revision_cache(self) -> None:
        calls = []
        sha = "b" * 40

        def read():
            calls.append(sha)
            return b"ok"

        with qa_workspace.reuse_command_context():
            qa_workspace.cached_git_read(".", ("rev-parse", sha), read)
            with qa_workspace.reuse_command_context():
                qa_workspace.cached_git_read(".", ("rev-parse", sha), read)
                qa_workspace.cached_git_read(".", ("rev-parse", "--verify", sha), read)
                qa_workspace.cached_git_read(".", ("rev-parse", sha), read)
        self.assertEqual(2, len(calls))

    def test_windows_git_wrapper_resolves_the_real_binary(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            wrapper = Path(temporary) / "cmd/git.exe"
            direct = Path(temporary) / "ucrt64/bin/git.exe"
            wrapper.parent.mkdir()
            wrapper.write_bytes(b"wrapper")
            with patch("toolkit.core.qa_workspace.os.name", "nt"), patch(
                    "toolkit.core.qa_workspace.shutil.which", return_value=str(wrapper)):
                self.assertEqual(str(wrapper), qa_workspace.git_executable())
                direct.parent.mkdir(parents=True)
                direct.write_bytes(b"git")
                self.assertEqual(str(direct), qa_workspace.git_executable())

    def test_redaction_covers_headers_schemes_urls_and_structured_keys(self) -> None:
        value = redact({
            "message": (
                "Authorization: Bearer TOPSECRET\n"
                "Cookie: session=COOKIESECRET; theme=dark\n"
                "endpoint=https://user:URLSECRET@example.invalid\n"
                "fallback=Basic BASICSECRET"
            ),
            "client_secret": "STRUCTURED_SECRET",
        })
        rendered = str(value)
        for secret in ("TOPSECRET", "COOKIESECRET", "URLSECRET", "BASICSECRET", "STRUCTURED_SECRET"):
            self.assertNotIn(secret, rendered)
        self.assertIn("[REDACTED]", rendered)

    @unittest.skipUnless(os.name == "nt", "Windows extended-length paths")
    def test_write_json_keeps_public_path_and_supports_long_windows_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / ("state-" + "x" * 100)
            target = root / ("run-" + "x" * 100) / ("attempt-" + "x" * 80 + ".json")
            try:
                self.assertEqual(target, write_json(target, {"status": "ready"}))
                self.assertEqual(target, write_json(target, {"status": "collected"}))
                self.assertIn('"collected"', io_path(target).read_text(encoding="utf-8"))
            finally:
                if root.is_dir():
                    shutil.rmtree(io_path(root))

    @unittest.skipUnless(os.name == "nt", "Windows sharing violations")
    def test_write_json_retries_windows_replace_and_preserves_target_on_failure(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "state.json"
            write_json(target, {"status": "ready"})
            actual_replace = os.replace
            transient = OSError(13, "sharing violation", None, 32)
            attempts = 0

            def replace(source, dest):
                nonlocal attempts
                attempts += 1
                if attempts == 1:
                    raise transient
                actual_replace(source, dest)

            with patch("toolkit.core.artifacts.os.replace", side_effect=replace):
                write_json(target, {"status": "collected"})
            self.assertEqual(2, attempts)
            previous = target.read_bytes()
            with patch("toolkit.core.artifacts.os.replace", side_effect=transient) as replace_mock:
                with self.assertRaises(PermissionError):
                    write_json(target, {"status": "unpublished"})
            self.assertEqual(5, replace_mock.call_count)
            self.assertIn(b'"collected"', previous)
            self.assertEqual(previous, target.read_bytes())
            self.assertEqual([target], list(target.parent.iterdir()))

    def test_skill_version_file_enforces_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            # 原独立 e2e 领域已合并进 python-api；对仍存在的每个领域验证元数据校验。
            for domain in DOMAIN_SKILL_VERSIONS:
                with self.subTest(domain=domain):
                    path = write_version_file(root, domain, {"fixture": True})
                    path.write_text(path.read_text(encoding="utf-8").replace(DOMAIN_SKILL_VERSIONS[domain], "old"), encoding="utf-8")
                    with self.assertRaisesRegex(DevflowError, "skill_version"):
                        require_version_file(root, domain)

    def test_e2e_is_not_a_standalone_domain(self) -> None:
        self.assertNotIn("e2e", DOMAIN_SKILL_VERSIONS)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.assertRaises(KeyError):
                write_version_file(root, "e2e", {"document_baseline": {"git_commit": None}})
            with self.assertRaises(KeyError):
                require_version_file(root, "e2e")

    def test_biz_flow_project_lock_is_owned_by_docs_root(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = write_version_file(root, "biz-flow", {"source": {"git_commit": None}})
            self.assertEqual(root / "docs" / "biz-flow" / "biz-flow-doc-generator-version.json", path)
            self.assertFalse((root / ".devflow.lock.json").exists())
            require_version_file(root, "biz-flow")

    def test_biz_flow_does_not_accept_old_root_lock(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            # 其它领域的权威锁与旧根锁都不能满足 biz-flow 的权威路径校验。
            write_version_file(root, "python-api", {"schema_version": 2, "repositories": {}})
            (root / ".devflow.lock.json").write_text(json.dumps({
                "source": {"git_commit": None},
                "skill": "biz-flow-doc-generator",
                "skill_version": DOMAIN_SKILL_VERSIONS["biz-flow"],
                "artifact_root": "docs/biz-flow",
            }), encoding="utf-8")
            with self.assertRaisesRegex(DevflowError, "docs.*biz-flow.*version.json"):
                require_version_file(root, "biz-flow")

    def test_config_schema_matches_runtime_optional_polling_contract(self) -> None:
        document = {
            "active_environment": "test",
            "defaults": {
                "safety": {
                    "database_control_enabled": False,
                    "mutable_configuration_enabled": False,
                    "message_publish_enabled": False,
                }
            },
        }
        schema = CONFIG_SCHEMA["files"]["qa/e2e/configuration/config.yaml"]
        self.assertEqual([], validate_schema(schema, document))


if __name__ == "__main__":
    unittest.main()
