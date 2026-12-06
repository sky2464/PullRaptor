"""Optional tree-sitter syntax worker for TypeScript, TSX and JavaScript (E04 protocol v1).

Reads one JSON request on stdin and writes one JSON result on stdout. It parses
bytes statically and never executes, imports or builds reviewed source.
Facts are limited to the `syntax` capability: top-level declarations and imports,
with byte spans. A file whose parse tree contains errors is reported as an
unsupported syntax gap and is not listed as completed.
"""

from __future__ import annotations

import base64
import hashlib
import json
import sys
from pathlib import PurePosixPath

PROTOCOL = "pullraptor_language_worker_v1"
CAPABILITY = "syntax"
PINS = (
    "tree-sitter==0.25.1",
    "tree-sitter-typescript==0.23.2",
    "tree-sitter-javascript==0.25.0",
)
# Grammar identity: changing any pin changes the digest the registry must match.
# The executable's own digest is checked separately by the operator registry.
GRAMMAR_DIGEST = hashlib.sha256("\n".join(PINS).encode("utf-8")).hexdigest()

DECLARATIONS = {
    "function_declaration": "function",
    "generator_function_declaration": "function",
    "class_declaration": "class",
    "abstract_class_declaration": "class",
    "interface_declaration": "interface",
    "type_alias_declaration": "type",
    "enum_declaration": "enum",
    "lexical_declaration": "variable",
    "variable_declaration": "variable",
}
IMPORT_KINDS = {"import_statement": "import"}
EXPORT_KIND = "export_statement"


def _grammar_for(path: str):
    """Pick the grammar by file suffix; returns None for unsupported suffixes."""
    import tree_sitter as ts
    import tree_sitter_javascript as tjs
    import tree_sitter_typescript as tts

    suffix = PurePosixPath(path).suffix.lower()
    if suffix == ".ts":
        return ts.Language(tts.language_typescript())
    if suffix == ".tsx":
        return ts.Language(tts.language_tsx())
    if suffix in {".js", ".jsx", ".mjs", ".cjs"}:
        return ts.Language(tjs.language())
    return None


def _top_level_facts(path: str, root) -> list[dict[str, object]]:
    facts: list[dict[str, object]] = []

    def _record(kind: str, node, name: str | None, exported: bool) -> None:
        facts.append({
            "capability": CAPABILITY,
            "path": path,
            "kind": kind,
            "name": name,
            "exported": exported,
            "start_byte": node.start_byte,
            "end_byte": node.end_byte,
        })

    for node in root.children:
        target = node
        exported = False
        if node.type == EXPORT_KIND:
            exported = True
            declaration = node.child_by_field_name("declaration")
            if declaration is None:
                _record("export", node, None, exported)
                continue
            target = declaration
        if target.type in IMPORT_KINDS:
            _record(IMPORT_KINDS[target.type], target, None, False)
        elif target.type in DECLARATIONS:
            kind = DECLARATIONS[target.type]
            if target.type in {"lexical_declaration", "variable_declaration"}:
                for child in target.children:
                    name_node = child.child_by_field_name("name") if child.type == "variable_declarator" else None
                    if name_node is not None:
                        _record(kind, target, name_node.text.decode("utf-8", "replace"), exported)
            else:
                name_node = target.child_by_field_name("name")
                name = name_node.text.decode("utf-8", "replace") if name_node is not None else None
                _record(kind, target, name, exported)
    return facts


def _result_for_key(key: str, source: bytes) -> tuple[bool, list[dict[str, object]], str | None]:
    """Return (completed, facts, unsupported_cause) for one scope key (path)."""
    import tree_sitter as ts

    language = _grammar_for(key)
    if language is None:
        return False, [], "unsupported_suffix"
    parser = ts.Parser(language)
    tree = parser.parse(source)
    if tree.root_node.has_error:
        return False, [], "syntax_error"
    return True, _top_level_facts(key, tree.root_node), None


def run(raw: bytes) -> dict[str, object]:
    request = json.loads(raw.decode("utf-8"))
    if request.get("protocol") != PROTOCOL:
        raise ValueError("unexpected protocol")
    if request.get("capability") != CAPABILITY:
        raise ValueError("unsupported capability")
    scope_keys = list(request.get("scope_keys", []))
    blobs = {path: base64.b64decode(data) for path, data in request.get("source_blobs", [])}

    completed: list[str] = []
    facts: list[dict[str, object]] = []
    unsupported: list[str] = []
    for key in scope_keys:
        source = blobs.get(key)
        if source is None:
            unsupported.append("missing_source")
            continue
        try:
            done, key_facts, cause = _result_for_key(key, source)
        except Exception:  # parser failure stays a visible gap, never a fact
            unsupported.append("parser_error")
            continue
        if done:
            completed.append(key)
            facts.extend(key_facts)
        elif cause is not None:
            unsupported.append(cause)
    return {
        "protocol": PROTOCOL,
        "contract_digest": request.get("contract_digest", ""),
        "completed_keys": completed,
        "content_facts": facts,
        "unsupported": sorted(set(unsupported)),
        "producer_digest": GRAMMAR_DIGEST,
    }


def main() -> int:
    raw = sys.stdin.buffer.read()
    try:
        result = run(raw)
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
        return 2
    sys.stdout.write(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
