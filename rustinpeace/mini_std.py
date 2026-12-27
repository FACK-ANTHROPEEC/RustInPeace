"""Names shared by module resolution and the supported standard library.

The checker has one implementation for an item reexported by several
libraries. Keep the source library until resolution has checked availability.
For example, an alloc collections glob must never expose std's HashMap.
"""
from .diagnostics import CompileError


_MODULES = {
    "cmp": "min max Ordering Reverse PartialOrd Ord PartialEq Eq",
    "clone": "Clone",
    "marker": "Copy",
    "convert": "From Into AsRef",
    "ops": "Drop",
    "default": "Default",
    "vec": "Vec IntoIter",
    "mem": "swap drop take replace",
    "hint": "unreachable_unchecked",
    "iter": "once Once Peekable Fuse Iterator IntoIterator",
    "fs": "File read read_to_string write",
    "path": "Path PathBuf",
    "ffi": "OsStr OsString",
    "io": "Read Write BufRead BufReader Cursor stdin stdout stderr Error Result read_to_string",
    "fmt": "Formatter Result Error Debug Display Write",
    "hash": "Hash",
    "process": "exit",
    "env": "args args_os",
    "collections": "HashMap BTreeMap HashSet VecDeque",
    "string": "String ToString",
    "borrow": "Cow ToOwned",
    "str": "Bytes",
    "boxed": "Box",
    "option": "Option",
    "result": "Result",
}

MINI_STD = {("std", module) for module in _MODULES}
MINI_STD.update(("std", module, item)
                for module, names in _MODULES.items() for item in names.split())
MINI_STD.update({
    ("std", "collections", "hash_map", "HashMap"),
    ("std", "collections", "btree_map", "BTreeMap"),
    ("std", "collections", "hash_set", "HashSet"),
    ("std", "collections", "vec_deque", "VecDeque"),
})

CORE_MACROS = frozenset("assert assert_eq assert_ne debug_assert debug_assert_eq debug_assert_ne "
                        "panic matches write writeln todo unreachable unimplemented stringify "
                        "concat include_bytes include_str env option_env cfg line column file".split())
ALLOC_MACROS = frozenset(("vec", "format"))
STD_MACROS = ALLOC_MACROS | CORE_MACROS | {"print", "println", "eprint", "eprintln"}
MACROS = {"core": CORE_MACROS, "alloc": ALLOC_MACROS, "std": STD_MACROS}
MINI_STD.update(("std", macro) for macro in STD_MACROS)
MINI_STD.update(("std", "collections", module) for module in
                ("hash_map", "hash_set", "btree_map", "vec_deque"))
MINI_STD.update(("std", module, ty, variant) for module, ty, variant in (
    ("option", "Option", "Some"), ("option", "Option", "None"),
    ("result", "Result", "Ok"), ("result", "Result", "Err")))

_CORE = {"str", "hint", "cmp", "mem", "iter", "fmt", "hash", "result", "option", "clone", "marker", "default",
         "convert", "ops"}
_ALLOC = {"borrow", "boxed", "string", "vec"}
EXPORTS = {
    "core": {p[1:] for p in MINI_STD if p[1] in _CORE},
    "alloc": {p[1:] for p in MINI_STD if p[1] in _ALLOC},
    "std": {p[1:] for p in MINI_STD},
}
EXPORTS["alloc"].update(p[1:] for p in MINI_STD if p[1] == "collections" and
                        (len(p) == 2 or p[2] in {"BTreeMap", "VecDeque", "btree_map", "vec_deque"}))
for _lib, _macros in MACROS.items():
    EXPORTS[_lib].update((_macro,) for _macro in _macros)


def library_path(source, span, *, importing=False):
    """Return the IR path for one fully resolved library path.

    A method or associated constant may follow an exported type. Its own
    lookup still belongs to the type checker. Preserve unresolved std imports
    for the checker's existing typo diagnostics.
    """
    root, *parts = source
    tail = tuple(parts)
    if root != "std" and tail:
        exports = EXPORTS[root]
        target = tail[:-1] if tail[-1] in ("*", "self") else tail
        associated = len(target) > 1 and target[:-1] in exports and target[-2][:1].isupper()
        if target and target not in exports and not (associated and not importing):
            what = "unresolved import" if importing else "failed to resolve"
            raise CompileError(f"{what} `{'::'.join(source)}`",
                               code="E0432" if importing else "E0433", span=span)
    return ["std", *parts]


def type_name(path):
    """Reduce an imported or qualified type to the spelling used in the IR."""
    if path == ("std", "str", "Bytes"):
        return "Iter<u8>"
    if path not in MINI_STD or not path[-1][0].isupper():
        return None
    if path[-2] in ("io", "fmt") and path[-1] in ("Result", "Error"):
        return "::".join(path[-2:])
    return path[-1]


def import_name(item):
    local = item.alias or item.path[-1]
    if local == "self":
        local = item.path[-2]
    if local == "_":
        # Multiple traits may be brought into scope anonymously.
        return "_:" + "::".join(item.path)
    return local
