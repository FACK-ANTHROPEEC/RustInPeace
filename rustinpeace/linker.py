"""Load and link checked Rust crates into one program for Python emission."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import os
from pathlib import Path

from . import ast_nodes as A
from .configuration import BuildConfig
from .dependencies import resolve_dependencies
from .diagnostics import CompileError
from .modules import load_program


@dataclass(frozen=True)
class CrateInfo:
    """The build inputs for one crate. Import IDs index Compilation.crates."""
    entry: str
    manifest: str | None
    config: BuildConfig
    imports: dict[str, int]
    sources: tuple[str, ...]
    assets: tuple[str, ...]


@dataclass
class _Unit:
    info: CrateInfo
    program: A.Program
    sources: dict[str, str]


def _assemble(units, index):
    """Attach only the transitive dependencies of this independently checked root."""
    needed = set()
    pending = list(units[index].info.imports.values())
    while pending:
        child = pending.pop()
        if child not in needed:
            needed.add(child)
            pending.extend(units[child].info.imports.values())

    root = units[index]
    sources = dict(root.sources)
    assets = dict.fromkeys(root.info.assets)
    program = A.Program(list(root.program.items))
    program.no_std = getattr(root.program, "no_std", False)
    # Keep internal module names out of the ordinary module lookup tree.
    # Only this crate's direct imports enter its external crate prelude.
    reserved = {item.name for item in program.items if isinstance(item, A.ModDecl)}
    names = {}
    for child in sorted(needed):
        unit = units[child]
        name = unit.info.config.crate
        if name in reserved:
            name = f"_rpdep_{child}_{name}"
            while name in reserved:
                name += "_"
        reserved.add(name)
        names[child] = name
        sources.update(unit.sources)
        assets.update(dict.fromkeys(unit.info.assets))
        module = A.ModDecl(name, unit.program.items, visibility="pub")
        module.no_std = getattr(unit.program, "no_std", False)
        program.items.append(module)
    program.assets = tuple(assets)
    program.external_crates = set(names.values())
    program.extern_prelude = {}
    for key in [*sorted(needed), index]:
        path = () if key == index else (names[key],)
        program.extern_prelude[path] = {
            alias: (names[child],) for alias, child in units[key].info.imports.items()
        }
    return program, sources


def link_project(project, config, analyze):
    """Load each crate once, then check in dependency order with isolated roots."""
    graph = resolve_dependencies(project, test=config.test) if project.dependencies else ()
    units = []
    offset = 0

    def display(path):
        if path and path.is_absolute() and not project.entry.is_absolute():
            try:
                return Path(os.path.relpath(path))
            except ValueError:
                pass  # An explicit path on another Windows drive stays absolute.
        return path

    def load(entry, manifest, options, imports):
        nonlocal offset
        entry, manifest = display(entry), display(manifest)
        macros = {alias: getattr(units[child].program, "macro_exports", {})
                  for alias, child in imports.items()}
        program, sources, filename = load_program(entry, config=options, source_offset=offset,
                                                   macro_imports=macros)
        offset += len(sources)
        info = CrateInfo(filename, str(manifest) if manifest else None, options,
                         imports, tuple(sources), program.assets)
        units.append(_Unit(info, program, sources))
        return len(units) - 1

    by_path = {}

    def imports(edges):
        return {alias: by_path[path] for alias, path in edges.items()}

    for node in graph[:-1]:
        lib = node.library
        options = BuildConfig(False, config.release, node.features, node.name, node.version, lib.crate_name)
        by_path[node.manifest] = load(lib.entry, node.manifest, options, imports(node.regular))

    direct = imports(graph[-1].imports) if graph else {}
    if project.linked_library:
        lib = project.linked_library
        if lib.crate_name in direct:
            raise CompileError(f"package library name conflicts with dependency `{lib.crate_name}`")
        options = BuildConfig(False, config.release, config.features, project.package,
                              project.version, lib.crate_name)
        regular = imports(graph[-1].regular) if graph else {}
        direct[lib.crate_name] = load(lib.entry, project.manifest, options, regular)
    root = load(project.entry, project.manifest, config, direct)
    for i, unit in enumerate(units):
        tree, sources = _assemble(units, i)
        if i != root:
            # Flattening and type checking annotate their input. Protect the
            # original AST for sibling dependents and the final linked target.
            try:
                tree = deepcopy(tree)
            except RecursionError:
                error = CompileError("library nesting exceeds the analysis recursion limit",
                                     span=A.Span(1, 1, 1, 1, unit.info.entry))
                error.sources = sources
                raise error from None
        result = analyze(tree, unit.info.entry, sources, i == root and not project.library,
                         unit.info.config)
    return result, tuple(u.info for u in units)
