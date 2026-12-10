"""Shared AST/source lookup helpers for modular plugin contract tests."""
import ast
import re
from pathlib import Path
from typing import Iterator, List, Tuple

ROOT = Path(__file__).resolve().parent
MAIN_PATH = ROOT / "main.py"
SCHEMA_PATH = ROOT / "_conf_schema.json"
PKG_DIR = ROOT / "pet_market"


def plugin_python_files() -> List[Path]:
    files = [MAIN_PATH]
    if PKG_DIR.exists():
        files.extend(sorted(PKG_DIR.rglob("*.py")))
    return files


def iter_trees_and_sources() -> Iterator[Tuple[Path, ast.Module, str]]:
    for path in plugin_python_files():
        source = path.read_text(encoding="utf-8-sig")
        yield path, ast.parse(source, filename=str(path)), source


def combined_plugin_source() -> str:
    return "\n\n".join(path.read_text(encoding="utf-8-sig") for path in plugin_python_files())


def find_method_node_and_source(name: str) -> Tuple[ast.AST, str]:
    """Locate a method definition across Main, MarketManager, and all domain/core mixins."""
    for _, tree, source in iter_trees_and_sources():
        lines = source.splitlines()
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == name:
                        return item, "\n".join(lines[item.lineno - 1 : item.end_lineno])
    raise AssertionError(f"method {name!r} not found in plugin sources")


def method_source(name: str) -> str:
    return find_method_node_and_source(name)[1]


def find_constant_assignment(name: str) -> Tuple[ast.AST, str]:
    for _, tree, source in iter_trees_and_sources():
        lines = source.splitlines()
        for node in tree.body:
            if isinstance(node, ast.Assign):
                if any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
                    return node, "\n".join(lines[node.lineno - 1 : node.end_lineno])
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == name:
                return node, "\n".join(lines[node.lineno - 1 : node.end_lineno])
    raise AssertionError(f"constant {name!r} not found in plugin sources")


def registered_command_names() -> set[str]:
    """Return all registered AstrBot command names (supports both @filter.command and COMMAND_ROUTES)."""
    registered: set[str] = set()
    for _, tree, _ in iter_trees_and_sources():
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr == "command" and node.args:
                    if isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                        registered.add(node.args[0].value)
        for node in tree.body:
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "COMMAND_ROUTES":
                routes = ast.literal_eval(node.value)
                for _, cmd_name, _ in routes:
                    registered.add(cmd_name)
            elif isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "COMMAND_ROUTES" for t in node.targets):
                routes = ast.literal_eval(node.value)
                for _, cmd_name, _ in routes:
                    registered.add(cmd_name)
    return registered


def find_call_sites(pattern: str) -> set[str]:
    """Find enclosing method names for all regex matches of ``pattern`` across plugin sources."""
    sites: set[str] = set()
    for _, tree, source in iter_trees_and_sources():
        lines = source.splitlines()
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        body = "\n".join(lines[item.lineno - 1 : item.end_lineno])
                        if re.search(pattern, body):
                            sites.add(item.name)
    return sites
