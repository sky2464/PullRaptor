"""Optional tree-sitter syntax worker (E04 protocol v1).

Covers TypeScript, TSX, JavaScript (JS/TS grammars), C#, Ruby, Swift, Bash and SQL. Reads one JSON
request on stdin and writes one JSON result on stdout. It parses bytes statically
and never executes, imports or builds reviewed source.

Facts are limited to the `syntax` capability: declarations and imports with byte
spans. A file whose parse tree contains errors is an unsupported syntax gap and is
never listed as completed. Facts describe syntax only; they are not evaluated
semantic claims.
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
    "tree-sitter-c-sharp==0.24.0",
    "tree-sitter-ruby==0.23.1",
    "tree-sitter-swift==0.7.4",
    "tree-sitter-bash==0.25.1",
    "tree-sitter-sql==0.3.13",
)
# Grammar identity: changing any pin changes this digest. The registry pins it.
GRAMMAR_DIGEST = hashlib.sha256("\n".join(PINS).encode("utf-8")).hexdigest()

LANGUAGE_BY_SUFFIX = {
    ".ts": "javascript_typescript",
    ".tsx": "javascript_typescript",
    ".js": "javascript_typescript",
    ".jsx": "javascript_typescript",
    ".mjs": "javascript_typescript",
    ".cjs": "javascript_typescript",
    ".cs": "csharp",
    ".rb": "ruby",
    ".swift": "swift",
    ".sh": "bash",
    ".bash": "bash",
    ".sql": "sql",
}

TS_DECLARATIONS = {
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
CS_DECLARATIONS = {
    "class_declaration": "class",
    "struct_declaration": "struct",
    "interface_declaration": "interface",
    "enum_declaration": "enum",
    "record_declaration": "record",
    "method_declaration": "method",
}
CS_CONTAINERS = {"namespace_declaration", "file_scoped_namespace_declaration", "declaration_list"}
RB_DECLARATIONS = {"class": "class", "module": "module", "method": "method", "singleton_method": "method"}
RB_IMPORT_CALLS = {"require", "require_relative", "load"}
RB_CONTAINERS = {"body_statement"}
SWIFT_DECLARATIONS = {"class_declaration": None, "protocol_declaration": "protocol", "function_declaration": "function"}
SWIFT_CONTAINERS = {"class_body", "protocol_body", "source_file"}
SH_IMPORT_COMMANDS = {"source", "."}
SQL_CREATE_PREFIX = "create_"


def _text(node) -> str:
    return node.text.decode("utf-8", "replace") if node is not None else ""


def _fact(path: str, kind: str, node, name: str | None, **extra: object) -> dict[str, object]:
    fact: dict[str, object] = {
        "capability": CAPABILITY,
        "path": path,
        "kind": kind,
        "name": name,
        "start_byte": node.start_byte,
        "end_byte": node.end_byte,
    }
    fact.update(extra)
    return fact


def _language_objects(language: str):
    import tree_sitter as ts

    if language == "javascript_typescript":
        return None  # resolved per suffix below
    if language == "csharp":
        import tree_sitter_c_sharp as cs

        return ts.Language(cs.language())
    if language == "ruby":
        import tree_sitter_ruby as rb

        return ts.Language(rb.language())
    if language == "swift":
        import tree_sitter_swift as sw

        return ts.Language(sw.language())
    if language == "bash":
        import tree_sitter_bash as sh

        return ts.Language(sh.language())
    if language == "sql":
        import tree_sitter_sql as sq

        return ts.Language(sq.language())
    raise ValueError("unknown language")


def _grammar_for(path: str):
    """Return a tree-sitter Language for the path suffix, or None if unsupported."""
    import tree_sitter as ts

    suffix = PurePosixPath(path).suffix.lower()
    language = LANGUAGE_BY_SUFFIX.get(suffix)
    if language is None:
        return None
    if language == "javascript_typescript":
        import tree_sitter_javascript as tjs
        import tree_sitter_typescript as tts

        if suffix == ".ts":
            return ts.Language(tts.language_typescript())
        if suffix == ".tsx":
            return ts.Language(tts.language_tsx())
        return ts.Language(tjs.language())
    return _language_objects(language)


def _ts_facts(path: str, root) -> list[dict[str, object]]:
    facts: list[dict[str, object]] = []
    for node in root.children:
        target, exported = node, False
        if node.type == "export_statement":
            exported = True
            declaration = node.child_by_field_name("declaration")
            if declaration is None:
                facts.append(_fact(path, "export", node, None, exported=True))
                continue
            target = declaration
        if target.type == "import_statement":
            facts.append(_fact(path, "import", target, None, exported=False))
        elif target.type in TS_DECLARATIONS:
            kind = TS_DECLARATIONS[target.type]
            if target.type in {"lexical_declaration", "variable_declaration"}:
                for child in target.children:
                    if child.type == "variable_declarator" and child.child_by_field_name("name") is not None:
                        facts.append(_fact(path, kind, target, _text(child.child_by_field_name("name")), exported=exported))
            else:
                facts.append(_fact(path, kind, target, _text(target.child_by_field_name("name")) or None, exported=exported))
    return facts


def _cs_walk(path: str, node, container: str | None, out: list[dict[str, object]]) -> None:
    for child in node.children:
        if child.type == "using_directive":
            named = [c for c in child.named_children if c.type in {"identifier", "qualified_name"}]
            out.append(_fact(path, "import", child, _text(named[0]) if named else None, container=container))
        elif child.type in CS_DECLARATIONS:
            name = _text(child.child_by_field_name("name")) or None
            out.append(_fact(path, CS_DECLARATIONS[child.type], child, name, container=container))
            body = child.child_by_field_name("body")
            if body is not None and child.type != "method_declaration":
                _cs_walk(path, body, name, out)
        elif child.type in CS_CONTAINERS:
            _cs_walk(path, child, container, out)


def _rb_walk(path: str, node, container: str | None, out: list[dict[str, object]]) -> None:
    for child in node.children:
        if not child.is_named:
            continue  # keyword tokens such as `class` share node type names with declarations
        if child.type == "call":
            method = child.child_by_field_name("method") or (child.named_children[0] if child.named_children else None)
            if method is not None and _text(method) in RB_IMPORT_CALLS and container is None:
                arguments = child.child_by_field_name("arguments")
                target = None
                if arguments is not None:
                    first = next((c for c in arguments.named_children), None)
                    if first is not None and first.type == "string":
                        content = next((c for c in first.named_children if c.type == "string_content"), None)
                        target = _text(content) or None
                out.append(_fact(path, "import", child, target, container=container))
        elif child.type in RB_DECLARATIONS:
            name_node = child.child_by_field_name("name")
            name = _text(name_node) or None
            out.append(_fact(path, RB_DECLARATIONS[child.type], child, name, container=container))
            if child.type in {"class", "module"}:
                _rb_walk(path, child, name, out)
        elif child.type in RB_CONTAINERS or child.type == "program":
            _rb_walk(path, child, container, out)


def _swift_walk(path: str, node, container: str | None, out: list[dict[str, object]]) -> None:
    for child in node.children:
        if not child.is_named:
            continue
        if child.type == "import_declaration":
            out.append(_fact(path, "import", child, _text(child.named_children[-1]) if child.named_children else None,
                             container=container))
        elif child.type in SWIFT_DECLARATIONS:
            name_node = child.child_by_field_name("name")
            name = _text(name_node) or None
            kind = SWIFT_DECLARATIONS[child.type]
            if kind is None:  # class, struct, enum or extension share one node type; keep the keyword
                keyword = child.children[0].type if child.children else "class"
                kind = keyword if keyword in {"class", "struct", "enum", "extension", "actor"} else "class"
            out.append(_fact(path, kind, child, name, container=container))
            if child.type == "class_declaration" or child.type == "protocol_declaration":
                _swift_walk(path, child, name, out)
        elif child.type in SWIFT_CONTAINERS:
            _swift_walk(path, child, container, out)


def _sh_walk(path: str, node, out: list[dict[str, object]]) -> None:
    for child in node.children:
        if not child.is_named:
            continue
        if child.type == "function_definition":
            name = _text(child.child_by_field_name("name")) or None
            out.append(_fact(path, "function", child, name))
        elif child.type == "command":
            command = child.child_by_field_name("name")
            if command is not None and _text(command) in SH_IMPORT_COMMANDS:
                arguments = [c for c in child.named_children if c.type in {"word", "string", "raw_string"}]
                target = _text(arguments[0]) if arguments else None
                out.append(_fact(path, "import", child, target))
        elif child.type in {"program", "compound_statement"}:
            _sh_walk(path, child, out)


def _sql_walk(path: str, node, out: list[dict[str, object]]) -> None:
    for child in node.children:
        if child.type == "statement":
            for stmt in child.named_children:
                if stmt.type.startswith(SQL_CREATE_PREFIX):
                    kind = stmt.type[len(SQL_CREATE_PREFIX):]
                    ref = next((n for n in _descendants(stmt) if n.type == "object_reference"), None)
                    out.append(_fact(path, kind, stmt, _text(ref) or None))
        elif child.type == "program":
            _sql_walk(path, child, out)


def _descendants(node):
    stack = list(node.children)
    while stack:
        current = stack.pop(0)
        yield current
        stack.extend(current.children)


def _facts_for(path: str, root) -> list[dict[str, object]]:
    suffix = PurePosixPath(path).suffix.lower()
    language = LANGUAGE_BY_SUFFIX[suffix]
    if language == "javascript_typescript":
        return _ts_facts(path, root)
    out: list[dict[str, object]] = []
    if language == "csharp":
        _cs_walk(path, root, None, out)
    elif language == "ruby":
        _rb_walk(path, root, None, out)
    elif language == "swift":
        _swift_walk(path, root, None, out)
    elif language == "bash":
        _sh_walk(path, root, out)
    else:
        _sql_walk(path, root, out)
    return out


def _result_for_key(key: str, source: bytes) -> tuple[bool, list[dict[str, object]], str | None]:
    """Return (completed, facts, unsupported_cause) for one scope key (path)."""
    import tree_sitter as ts

    language = _grammar_for(key)
    if language is None:
        return False, [], "unsupported_suffix"
    tree = ts.Parser(language).parse(source)
    if tree.root_node.has_error:
        return False, [], "syntax_error"
    return True, _facts_for(key, tree.root_node), None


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
