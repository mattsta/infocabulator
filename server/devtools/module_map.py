"""Print the server's module map from the code: each module with its docstring's first line.

    uv run python -m devtools.module_map          # paste into docs/architecture.md §3

The conformance test checks that every module is named in that section.
"""

from __future__ import annotations

import ast
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "src/infocabulator"


def summary(path: Path) -> str:
    doc = ast.get_docstring(ast.parse(path.read_text())) or ""
    return doc.strip().splitlines()[0].rstrip(".") if doc.strip() else ""


def modules() -> list[tuple[str, str]]:
    """(relative path, summary) for every module, packages first-level grouped."""
    out = []
    for path in sorted(PACKAGE.rglob("*.py")):
        rel = path.relative_to(PACKAGE)
        if path.name == "__init__.py" and len(rel.parts) == 1:
            continue
        out.append((str(rel), summary(path)))
    return out


def main() -> None:
    print("infocabulator/")
    group = None
    for rel, text in modules():
        parts = Path(rel).parts
        if len(parts) > 1 and parts[0] != group:
            group = parts[0]
            init = PACKAGE / group / "__init__.py"
            print(f"  {group + '/':<20}{summary(init) if init.exists() else ''}")
        if parts[-1] == "__init__.py":
            continue
        name = "/".join(parts[1:]) if len(parts) > 1 else parts[0]
        indent = "    " if len(parts) > 1 else "  "
        print(f"{indent}{name:<{22 - len(indent)}}{text}")


if __name__ == "__main__":
    main()
