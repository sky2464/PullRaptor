"""Protocol tests for the Swift, Bash and SQL syntax worker support.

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


def _parsers_available() -> bool:
    proc = subprocess.run([sys.executable, "-c", "import tree_sitter_swift, tree_sitter_bash, tree_sitter_sql"],
                          capture_output=True, env={"PYTHONNOUSERSITE": "1"})
    return proc.returncode == 0


def _run(files: dict[str, bytes]) -> dict:
    payload = json.dumps({
        "protocol": "pullraptor_language_worker_v1",
        "contract_digest": "contract",
        "scope_keys": list(files),
        "language": "x",
        "grammar_digest": "",
        "capability": "syntax",
        "source_blobs": [[p, base64.b64encode(d).decode("ascii")] for p, d in files.items()],
    }).encode("utf-8")
    proc = subprocess.run([sys.executable, str(WORKER)], input=payload, capture_output=True, timeout=60)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr.decode("utf-8", "replace"))
    return json.loads(proc.stdout)


@unittest.skipUnless(_parsers_available(), "pinned Swift/Bash/SQL parser packages not installed")
class SwiftBashSqlWorkerTests(unittest.TestCase):
    def test_swift_declarations_and_imports(self) -> None:
        out = _run({"A.swift": b"import Foundation\nclass A { func m() {} }\nstruct S {}\nprotocol P {}\nfunc top() {}\n"})
        self.assertEqual(out["completed_keys"], ["A.swift"])
        kinds = {(f["kind"], f["name"]) for f in out["content_facts"]}
        self.assertIn(("import", "Foundation"), kinds)
        self.assertIn(("class", "A"), kinds)
        self.assertIn(("struct", "S"), kinds)
        self.assertIn(("protocol", "P"), kinds)
        self.assertIn(("function", "top"), kinds)
        self.assertIn(("function", "m"), kinds)

    def test_bash_functions_and_source_commands(self) -> None:
        out = _run({"run.sh": b"#!/bin/bash\nsource ./lib.sh\nfoo() { echo hi; }\nfunction bar { :; }\n"})
        self.assertEqual(out["completed_keys"], ["run.sh"])
        kinds = {(f["kind"], f["name"]) for f in out["content_facts"]}
        self.assertIn(("import", "./lib.sh"), kinds)
        self.assertIn(("function", "foo"), kinds)
        self.assertIn(("function", "bar"), kinds)

    def test_sql_create_statements(self) -> None:
        out = _run({"schema.sql": b"CREATE TABLE t (id int);\nCREATE VIEW v AS SELECT 1;\n"})
        self.assertEqual(out["completed_keys"], ["schema.sql"])
        kinds = {(f["kind"], f["name"]) for f in out["content_facts"]}
        self.assertIn(("table", "t"), kinds)
        self.assertIn(("view", "v"), kinds)

    def test_sql_outside_grammar_is_a_gap(self) -> None:
        out = _run({"bad.sql": b"SELECT * FROM x WHERE ;;; ((\n"})
        self.assertEqual(out["completed_keys"], [])
        self.assertIn("syntax_error", out["unsupported"])


if __name__ == "__main__":
    unittest.main()
