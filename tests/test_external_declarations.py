"""Trusted `external_packages` declarations: policy validation and import resolution."""

import time
import unittest

from pullraptor.config import load_config
from pullraptor.models import BlobRef, Deadline, Limits, Snapshot
from pullraptor.python_facts import bind_facts, extract_python, resolve_context


def _resolve(code: bytes, declared: frozenset[str], extra_paths: tuple[str, ...] = ()):
    limits = Limits()
    res = extract_python(code, limits, Deadline(started_at=time.monotonic(), duration_seconds=30.0))
    facts = res.content
    assert facts is not None
    blob = BlobRef(path="app.py", path_bytes=b"app.py", mode="100644", blob_oid="123", size=len(code))
    extras = tuple(BlobRef(path=p, path_bytes=p.encode(), mode="100644", blob_oid="9", size=1) for p in extra_paths)
    snap = Snapshot(oid="snap1", blobs=(blob, *extras))
    bound = bind_facts(facts, code, snap, "app.py", "head")
    return resolve_context((bound,), snap, declared)


class ExternalPackagePolicyTests(unittest.TestCase):
    def test_default_is_empty(self) -> None:
        self.assertEqual(load_config(None).external_packages, ())

    def test_declared_names_are_tuple(self) -> None:
        cfg = load_config(b'external_packages = ["tree_sitter", "tree_sitter_typescript"]\n')
        self.assertEqual(cfg.external_packages, ("tree_sitter", "tree_sitter_typescript"))

    def test_rejects_non_identifier_names(self) -> None:
        for bad in (b'external_packages = ["a.b"]\n', b'external_packages = [""]\n', b'external_packages = ["x-y"]\n'):
            with self.assertRaises(ValueError):
                load_config(bad)

    def test_ci_override_cannot_add_declared_external(self) -> None:
        base = b'external_packages = ["tree_sitter"]\n'
        with self.assertRaises(ValueError):
            load_config(base, {"external_packages": ("requests",)}, ci=True)
        # Removing or keeping a declared name is not an added suppression.
        cfg = load_config(base, {"external_packages": ("tree_sitter",)}, ci=True)
        self.assertEqual(cfg.external_packages, ("tree_sitter",))


class ExternalImportResolutionTests(unittest.TestCase):
    def test_undeclared_external_stays_unresolved(self) -> None:
        resolved, diags = _resolve(b"import requests\n", frozenset())
        self.assertTrue(any(d.code == "IMPORT_UNRESOLVED" for d in diags))
        kinds = {i["canonical"]: i["kind"] for i in resolved[0].resolved_imports}
        self.assertEqual(kinds["requests"], "unresolved")

    def test_declared_external_resolves_without_diagnostic(self) -> None:
        resolved, diags = _resolve(b"import tree_sitter_typescript as t\nfrom tree_sitter import Parser\n",
                                   frozenset({"tree_sitter", "tree_sitter_typescript"}))
        self.assertEqual([d.code for d in diags], [])
        kinds = {i["canonical"]: i["kind"] for i in resolved[0].resolved_imports}
        self.assertEqual(kinds["tree_sitter_typescript"], "declared_external")
        self.assertEqual(kinds["tree_sitter"], "declared_external")

    def test_declaration_covers_only_its_top_level_name(self) -> None:
        _, diags = _resolve(b"import tree_sitter_javascript\n", frozenset({"tree_sitter"}))
        self.assertTrue(any(d.code == "IMPORT_UNRESOLVED" for d in diags))

    def test_root_namespace_package_resolves_to_repo(self) -> None:
        paths = ("scripts/tool.py",)
        for code in (b"from scripts.tool import f\n", b"import scripts.tool\n", b"from scripts import tool\n"):
            resolved, diags = _resolve(code, frozenset(), paths)
            self.assertEqual([d.code for d in diags], [], code)
            self.assertEqual(resolved[0].resolved_imports[0]["kind"], "repo")

    def test_missing_namespace_member_directory_is_not_invented(self) -> None:
        _, diags = _resolve(b"import other.tool\n", frozenset(), ("scripts/tool.py",))
        self.assertTrue(any(d.code == "IMPORT_UNRESOLVED" for d in diags))


if __name__ == "__main__":
    unittest.main()
