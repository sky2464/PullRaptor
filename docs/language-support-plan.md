# Language structure support plan

Status: proposed. No language is admitted by this document. Each capability is claimed only after the acceptance evidence in [E04](superpowers/specs/2026-10-03-e04-language-workers.md) exists.

## Current state

- Structural analysis (`--profile structural`, the default) is implemented only for Python (`.py`, `.pyi`) through the in-kernel AST pipeline.
- Every other changed source file receives an `incomplete` `python_structure` receipt with cause `unsupported_language`, so the run reports exit 2 for that file. The diff profile remains available for any text file.
- An optional worker dispatch exists for `.ts`, `.tsx`, `.js`, `.jsx` and `.go` (`dispatch_language_workers_for_changes` in `src/pullraptor/review_execution.py`), but its results are serialized into the execution record only. They do not satisfy any coverage receipt, so they cannot clear the exit-2 gap.

## Constraints

1. The deterministic kernel keeps zero third-party runtime packages (`pyproject.toml`, AGENTS.md).
2. Parsers run outside the kernel as optional workers that speak `pullraptor_language_worker_v1`. The operator-owned registry pins each worker's executable digest and grammar digest. Workers never choose their own completeness; the coordinator validates every result against the requested scope.
3. Reviewed code is never executed, built, or imported. Parsing is static.
4. Each language/capability pair needs its own held-out evaluation before it is advertised (E04-A2: at least 30 positive and 30 negative-or-unknown cases per capability, plus real-repository evaluation).
5. Syntax support is not dataflow, CFG, call-graph, or authorization support. Those stay unavailable.

## Approach

Use tree-sitter grammars in optional, pinned workers, one worker per language family. Each worker:

- reads one bounded JSON request on stdin and writes one result on stdout;
- emits only `syntax` and `structure` facts: declarations, imports and exports, byte spans, and explicit unsupported-construct records;
- reports `ERROR` and `MISSING` nodes as syntax gaps for the affected scope, not as absent facts;
- is installed only from a pinned version with a recorded SHA-256 digest and license entry.

Candidate grammars, each verified on PyPI at the time of writing. Licenses must be confirmed before admission.

| Language | Grammar package (PyPI) | Latest seen | Proposed tier |
|---|---|---|---|
| TypeScript, TSX | tree-sitter-typescript | 0.23.2 | Wave 1: syntax and structure |
| JavaScript, JSX | tree-sitter-javascript | 0.25.0 | Wave 1: syntax and structure |
| C# | tree-sitter-c-sharp | 0.24.0 | Wave 2: syntax and structure |
| Ruby | tree-sitter-ruby | 0.23.1 | Wave 2: syntax and structure |
| Swift | tree-sitter-swift | 0.7.4 | Wave 3: syntax only, if evaluation passes |
| Shell (`.sh`, bash) | tree-sitter-bash | 0.25.1 | Limited: syntax only, function and source-command structure |
| SQL | tree-sitter-sql | 0.3.13 | Limited: syntax only; the grammar covers a subset of dialects, so expect many `unsupported` results |

Runtime: `tree-sitter` 0.27.0 (the Python binding), in a dedicated worker environment outside the kernel. Pin exact versions and digests in the registry.

## Increments

1. **This PR:** plan and capability matrix only. No behavior change.
2. **Worker protocol wiring and TypeScript/JavaScript syntax.** Add the tree-sitter worker, its registry entry, and fixtures. Have admitted syntax receipts clear the `unsupported_language` gap for TS/TSX/JS only when the worker completes the requested keys. Add adverse tests: missing receipt, extra capability, timeout, digest mismatch, and a syntax-error file that must stay a gap.
3. **C# and Ruby.** Same shape, each with its own evaluation set.
4. **Swift, Bash, SQL.** Syntax-only, or stay generic-diff-only with an explicit exit-2 message, depending on evaluation results.

## Open decisions for the owner

- Whether optional third-party parser packages are acceptable outside the kernel. The plan assumes yes, following E04.
- Whether to build the held-out evaluation sets now or to advertise only parser-level syntax support first.

## Non-goals

- No CFG, dataflow, call graph, or security rule for any new language in this plan.
- No dependency resolution or build-system execution for reviewed projects.
- No claim that a grammar alone makes a language "fully supported".
