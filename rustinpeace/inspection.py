"""Stable, JSON-friendly views of checked programs, without Python object IDs."""
from dataclasses import fields, is_dataclass

from . import ast_nodes as A
from .cfg import FlowStep, find_unreachable_blocks, local_liveness


def _location(node):
    span = getattr(node, "span", None)
    if not span:
        return {}
    return {"file": span.file, "line": span.line, "column": span.col,
            "end_line": span.end_line, "end_column": span.end_col}


def _typed_nodes(node, hir):
    if isinstance(node, (list, tuple)):
        for element in node:
            yield from _typed_nodes(element, hir)
    elif is_dataclass(node) and not isinstance(node, A.Span):
        ty = hir.node_types.get(id(node))
        kind = hir.call_kinds.get(id(node))
        if ty or kind:
            record = {"node": type(node).__name__, "span": _location(node)}
            if ty:
                record["type"] = ty
            if kind:
                record["call"] = kind
            if getattr(node, "moved_out", False):
                record["move"] = True
            if isinstance(node, (A.Ident, A.Field, A.MethodCall, A.Let)):
                record["name"] = node.name
            yield record
        for f in fields(node):
            if f.name != "span":
                yield from _typed_nodes(getattr(node, f.name), hir)


def inspect_hir(compilation):
    hir = compilation.hir
    return {
        "entry": compilation.filename,
        "files": list(compilation.sources),
        "assets": list(compilation.assets),
        "tests": [t.name for t in compilation.tests],
        "functions": {
            name: {"parameters": [[p.name, p.ty] for p in fn.params],
                   "return": fn.ret, "span": _location(fn)}
            for name, fn in hir.fns.items()
        },
        "aliases": {item.name: item.ty for item in hir.program.items if isinstance(item, A.TypeAlias)},
        "structs": hir.structs,
        "enums": hir.enums,
        "nodes": list(_typed_nodes(hir.program, hir)),
    }


def _step(stmt):
    if isinstance(stmt, FlowStep):
        record = {"node": stmt.kind, "span": _location(stmt)}
        if stmt.defines:
            record["binds"] = list(stmt.defines)
        return record
    return {"node": type(stmt).__name__, "span": _location(stmt)}


def inspect_cfg(compilation):
    result = {}
    for name, cfg in compilation.hir.cfgs.items():
        dead = set(find_unreachable_blocks(cfg))
        live_in, live_out = local_liveness(cfg)
        result[name] = {
            "entry": cfg.entry,
            "blocks": [
                {"id": bb.id, "terminator": bb.terminator, "successors": list(bb.succs),
                 "predecessors": list(bb.preds), "reachable": bb.id not in dead,
                 "live_in": sorted(live_in[bb.id]), "live_out": sorted(live_out[bb.id]),
                 "statements": [_step(stmt) for stmt in bb.stmts]}
                for bb in cfg.blocks.values()
            ],
        }
    return result


def inspect_dependencies(compilation):
    """Return a deterministic build-input inventory for a checked target."""
    return {
        "entry": compilation.filename,
        "release": compilation.config.release,
        "files": list(compilation.sources),
        "assets": list(compilation.assets),
        "manifests": list(dict.fromkeys(c.manifest for c in compilation.crates if c.manifest)),
        "crates": [
            {
                "id": i,
                "entry": c.entry,
                "manifest": c.manifest,
                "package": c.config.package,
                "version": c.config.version,
                "name": c.config.crate,
                "test": c.config.test,
                "features": sorted(c.config.features),
                "imports": dict(sorted(c.imports.items())),
                "files": list(c.sources),
                "assets": list(c.assets),
            }
            for i, c in enumerate(compilation.crates)
        ],
    }
