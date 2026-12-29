"""The repository follows its own working agreements (CLAUDE.md), checked on every run.

- Dependency direction: ``api/bridge → services/resolution/interchange → storage → domain``.
- ``domain/`` is pure: no I/O, no frameworks.
- Only ``container.py`` builds the Container.
- No paths of one machine in tracked files (it's meant to install anywhere, in public).
- Every make target is documented for operators (README or runbook).
"""

from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "server/src/infocabulator"

LAYER = {  # package → layer rank; a module may import only its own rank or lower
    "domain": 0,
    "content": 0,
    "embedding": 0,
    "storage": 1,
    "services": 2,
    "resolution": 2,
    "interchange": 2,
    "bridge": 3,
    "api": 4,
}
DOMAIN_FORBIDDEN = {"sqlite3", "httpx", "fastapi", "starlette", "uvicorn", "asyncio", "socket"}


def imports(path: Path) -> list[tuple[str, int]]:
    """(absolute infocabulator module, line) for each import of our own package."""
    parts = path.relative_to(PACKAGE.parent).with_suffix("").parts
    out = []
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.ImportFrom):
            if node.level:
                base = parts[: len(parts) - node.level]
                name = ".".join([*base, *(node.module.split(".") if node.module else [])])
            else:
                name = node.module or ""
            out.append((name, node.lineno))
        elif isinstance(node, ast.Import):
            out += [(a.name, node.lineno) for a in node.names]
    return out


def test_dependency_direction():
    wrong = []
    for path in PACKAGE.rglob("*.py"):
        package = path.relative_to(PACKAGE).parts[0]
        if package not in LAYER:
            continue
        for name, line in imports(path):
            target = name.split(".")[1] if name.startswith("infocabulator.") else None
            if target in LAYER and LAYER[target] > LAYER[package]:
                wrong.append(f"{path.relative_to(ROOT)}:{line} imports {name}")
    assert not wrong, "imports against the dependency direction:\n" + "\n".join(wrong)


def test_domain_is_pure():
    wrong = [
        f"{path.relative_to(ROOT)}:{line} imports {name}"
        for path in (PACKAGE / "domain").rglob("*.py")
        for name, line in imports(path)
        if name.split(".")[0] in DOMAIN_FORBIDDEN
    ]
    assert not wrong, "\n".join(wrong)


def test_only_the_container_module_builds_the_container():
    builders = [
        str(path.relative_to(ROOT))
        for path in PACKAGE.rglob("*.py")
        if path.name not in ("container.py", "cli.py", "app.py")
        and re.search(r"\bContainer\.build\(|\bContainer\(", path.read_text())
    ]
    assert not builders, builders


LOCAL_PATHS = re.compile(
    r"/Users/[A-Za-z]|/home/[a-z][a-z0-9_-]*/|~/repos/"  # conformance: allow
    r"|/var/folders/|/private/tmp/|C:\\Users\\"  # conformance: allow
)


def tracked_text_files() -> list[Path]:
    """Every file that is or will be in the repository (not ignored ones)."""
    # tracked files and new ones not yet committed (but not ignored ones): a new file must
    # not slip through until after it is committed
    names = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    return [
        ROOT / n for n in names if not n.endswith((".woff2", ".png", ".webp", ".lock", ".gguf"))
    ]


def test_no_machine_specific_paths_in_tracked_files():
    found = []
    for path in tracked_text_files():
        try:
            text = path.read_text()
        except (UnicodeDecodeError, FileNotFoundError):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if LOCAL_PATHS.search(line) and "conformance: allow" not in line:
                found.append(f"{path.relative_to(ROOT)}:{n}: {line.strip()[:100]}")
    assert not found, "paths of one machine (use generic ones):\n" + "\n".join(found)


def test_tools_run_as_uv_entry_points_never_python_dash_m():
    """Every tool is a ``uv run <entrypoint>`` — never the interpreter's -m / -c flags."""
    # the shell form, and the argument-list form in code (a "-m" item before our package);
    # both are built from pieces so the pattern never matches this file itself
    bad = re.compile(
        "python" + r" -[mc]\b" + "|" + r"""["']-[mc]["'],\s*["'](infocabulator|devtools)"""
    )
    found = [
        f"{path.relative_to(ROOT)}:{n}"
        for path in tracked_text_files()
        if path.exists() and path.suffix not in (".woff2",)
        for n, line in enumerate(path.read_text(errors="ignore").splitlines(), 1)
        if bad.search(line)
    ]
    assert not found, f"use a uv run entry point instead: {found}"


def test_every_entry_point_resolves_and_the_server_never_imports_devtools():
    import importlib
    import tomllib

    scripts = tomllib.loads((ROOT / "server/pyproject.toml").read_text())["project"]["scripts"]
    for name, target in scripts.items():
        module, func = target.split(":")
        assert callable(getattr(importlib.import_module(module), func)), name
    users = [
        f"{path.relative_to(ROOT)}:{line}"
        for path in PACKAGE.rglob("*.py")
        for name, line in imports(path)
        if name.split(".")[0] == "devtools"
    ]
    assert not users, users


def test_every_make_target_is_documented():
    targets = re.findall(r"^([a-z0-9-]+):.*## ", (ROOT / "Makefile").read_text(), re.M)
    docs = (ROOT / "README.md").read_text() + (ROOT / "docs/runbook.md").read_text()
    missing = [t for t in targets if t != "help" and f"make {t}" not in docs]
    assert not missing, f"make targets not in README or runbook: {missing}"


def test_every_module_is_in_the_architecture_module_map():
    text = (ROOT / "docs/architecture.md").read_text()
    section = text[text.index("## 3. Module map") : text.index("## 4. ")]
    missing = [
        str(path.relative_to(PACKAGE))
        for path in sorted(PACKAGE.rglob("*.py"))
        if path.name != "__init__.py" and path.name not in section
    ]
    assert not missing, f"not in docs/architecture.md §3: {missing} — `uv run infocab-module-map`"


def test_every_module_says_what_it_is_for():
    bare = [
        str(path.relative_to(PACKAGE))
        for path in sorted(PACKAGE.rglob("*.py"))
        if not ast.get_docstring(ast.parse(path.read_text()))
        and (path.name != "__init__.py" or path.stat().st_size)
    ]
    assert not bare, f"modules without a docstring: {bare}"


def test_architecture_flow_sections_are_in_order():
    text = (ROOT / "docs/architecture.md").read_text()
    numbers = [int(n) for n in re.findall(r"^### 4\.(\d+) ", text, re.M)]
    assert numbers == sorted(numbers), numbers
