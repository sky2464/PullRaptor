"""End-to-end: TypeScript/JavaScript changes complete `syntax` receipts through the pinned worker."""

import subprocess
import sys
import unittest

from pullraptor.kernel import review
from pullraptor.language_workers import LanguageRegistry, trusted_syntax_registry
from tests.helpers import make_repo


def _parsers_available() -> bool:
    proc = subprocess.run([sys.executable, "-c", "import tree_sitter, tree_sitter_typescript, tree_sitter_javascript"],
                          capture_output=True, env={"PYTHONNOUSERSITE": "1"})
    return proc.returncode == 0


class TsJsWiringTests(unittest.TestCase):
    def test_registry_pins_match_worker_files(self) -> None:
        import hashlib
        from pathlib import Path

        from pullraptor.language_workers import WORKER_EXECUTABLE_DIGEST, WORKER_GRAMMAR_DIGEST

        for entry in trusted_syntax_registry().entries:
            self.assertEqual(entry.grammar_digest, WORKER_GRAMMAR_DIGEST)
        entry = trusted_syntax_registry().entries[0]
        worker = Path(entry.executable_argv[-1])
        self.assertEqual(hashlib.sha256(worker.read_bytes()).hexdigest(), WORKER_EXECUTABLE_DIGEST)

    def test_missing_parsers_keep_gap(self) -> None:
        if _parsers_available():
            self.skipTest("parser packages installed; covered by the completion test")
        repo = make_repo({"app.ts": b"const x = 1;\n"})
        self.addCleanup(repo.cleanup)
        head = repo.commit({"app.ts": b"const x = 2;\n"})
        value, _, _ = review(repo.root, repo.commit_ids[0], head, exact_base=True, use_cache=False)
        self.assertEqual(value.execution["exit_code"], 2)
        self.assertFalse(any(r.capability == "syntax" and r.status == "complete" for r in value.receipts))

    def test_worker_completes_syntax_receipts(self) -> None:
        if not _parsers_available():
            self.skipTest("pinned parser packages not installed")
        repo = make_repo({"app.ts": b"export const x = 1;\n"})
        self.addCleanup(repo.cleanup)
        head = repo.commit({"app.ts": b"export function f(): number { return 2; }\n"})
        value, _, _ = review(repo.root, repo.commit_ids[0], head, exact_base=True, use_cache=False)
        syntax = [r for r in value.receipts if r.capability == "syntax"]
        self.assertEqual({r.status for r in syntax}, {"complete"})
        self.assertFalse(any(r.capability == "python_structure" and r.status == "incomplete"
                             and r.cause == "unsupported_language" for r in value.receipts))

    def test_csharp_and_ruby_completed_when_parsers_present(self) -> None:
        if not _parsers_available():
            self.skipTest("pinned parser packages not installed")
        repo = make_repo({"Svc.cs": b"class A { }\n", "tool.rb": b"def run; end\n"})
        self.addCleanup(repo.cleanup)
        head = repo.commit({"Svc.cs": b"class B { void M() {} }\n", "tool.rb": b"def go; end\n"})
        value, _, _ = review(repo.root, repo.commit_ids[0], head, exact_base=True, use_cache=False)
        syntax = [r for r in value.receipts if r.capability == "syntax"]
        self.assertEqual({r.status for r in syntax}, {"complete"})
        self.assertEqual(len(syntax), 4)

    def test_worker_exit_path_is_a_gap(self) -> None:
        # A registry entry pointing at a failing interpreter must stay an explicit gap.
        from dataclasses import replace

        broken = replace(trusted_syntax_registry().entries[0], executable_argv=(sys.executable, "-c", "raise SystemExit(3)"),
                         executable_digest="0" * 64)
        repo = make_repo({"app.js": b"const x = 1;\n"})
        self.addCleanup(repo.cleanup)
        head = repo.commit({"app.js": b"const x = 2;\n"})
        from unittest.mock import patch
        with patch("pullraptor.kernel.trusted_syntax_registry", return_value=LanguageRegistry(entries=(broken,))):
            value, _, _ = review(repo.root, repo.commit_ids[0], head, exact_base=True, use_cache=False)
        self.assertEqual(value.execution["exit_code"], 2)
        self.assertFalse(any(r.capability == "syntax" and r.status == "complete" for r in value.receipts))


if __name__ == "__main__":
    unittest.main()
