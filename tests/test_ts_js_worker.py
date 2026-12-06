"""Protocol tests for the optional TypeScript/JavaScript tree-sitter syntax worker.

Skipped unless the pinned parser packages are installed (see workers/tree_sitter/requirements.txt).
"""

from __future__ import annotations

import base64
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / "workers" / "tree_sitter" / "worker.py"
PROTOCOL = "pullraptor_language_worker_v1"

try:
    import tree_sitter  # noqa: F401
    import tree_sitter_javascript  # noqa: F401
    import tree_sitter_typescript  # noqa: F401

    HAVE_PARSERS = True
except ImportError:
    HAVE_PARSERS = False


def _request(scope_keys: list[str], blobs: dict[str, bytes]) -> bytes:
    return json.dumps({
        "protocol": PROTOCOL,
        "contract_digest": "contract",
        "scope_keys": scope_keys,
        "language": "typescript",
        "grammar_digest": "",
        "capability": "syntax",
        "source_blobs": [[path, base64.b64encode(data).decode("ascii")] for path, data in blobs.items()],
    }).encode("utf-8")


def _run(payload: bytes) -> dict:
    proc = subprocess.run([sys.executable, str(WORKER)], input=payload, capture_output=True, timeout=60)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr.decode("utf-8", "replace"))
    return json.loads(proc.stdout)


@unittest.skipUnless(HAVE_PARSERS, "pinned tree-sitter parser packages not installed")
class TypeScriptJavaScriptWorkerTests(unittest.TestCase):
    def test_declarations_imports_and_exports_have_byte_spans(self) -> None:
        src = b'export function f(a: number){return a}\nclass C {}\nimport x from "y";\n'
        out = _run(_request(["a.ts"], {"a.ts": src}))
        self.assertEqual(out["completed_keys"], ["a.ts"])
        self.assertEqual(out["unsupported"], [])
        kinds = {(f["kind"], f["name"], f["exported"]) for f in out["content_facts"]}
        self.assertIn(("function", "f", True), kinds)
        self.assertIn(("class", "C", False), kinds)
        self.assertIn(("import", None, False), kinds)
        for fact in out["content_facts"]:
            self.assertLessEqual(fact["start_byte"], fact["end_byte"])
            self.assertLessEqual(fact["end_byte"], len(src))
            self.assertEqual(fact["capability"], "syntax")

    def test_javascript_uses_javascript_grammar(self) -> None:
        out = _run(_request(["b.js"], {"b.js": b"function g(){}"}))
        self.assertEqual(out["completed_keys"], ["b.js"])
        self.assertEqual([(f["kind"], f["name"]) for f in out["content_facts"]], [("function", "g")])

    def test_syntax_error_is_a_gap_not_a_completed_key(self) -> None:
        out = _run(_request(["bad.ts"], {"bad.ts": b"function ("}))
        self.assertNotIn("bad.ts", out["completed_keys"])
        self.assertIn("syntax_error", out["unsupported"])
        self.assertEqual(out["content_facts"], [])

    def test_unsupported_suffix_and_missing_blob_are_gaps(self) -> None:
        out = _run(_request(["c.py", "d.ts"], {"c.py": b"x = 1"}))
        self.assertEqual(out["completed_keys"], [])
        self.assertIn("unsupported_suffix", out["unsupported"])
        self.assertIn("missing_source", out["unsupported"])

    def test_wrong_protocol_exits_nonzero(self) -> None:
        payload = json.dumps({"protocol": "other", "capability": "syntax"}).encode("utf-8")
        proc = subprocess.run([sys.executable, str(WORKER)], input=payload, capture_output=True, timeout=60)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, b"")

    def test_source_is_not_executed(self) -> None:
        marker = b'require("os").system("touch /tmp/pr-should-not-exist")\n'
        out = _run(_request(["m.js"], {"m.js": marker}))
        self.assertEqual(out["completed_keys"], ["m.js"])
        self.assertFalse(Path("/tmp/pr-should-not-exist").exists())


if __name__ == "__main__":
    unittest.main()
