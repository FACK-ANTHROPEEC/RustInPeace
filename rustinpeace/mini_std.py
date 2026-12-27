"""Names shared by module resolution and the supported standard library."""
_MODULES = {
    "cmp": "min max Ordering Reverse",
    "vec": "Vec IntoIter",
    "mem": "swap drop take replace",
    "iter": "once Once Iterator IntoIterator",
    "fs": "File read read_to_string write",
    "io": "Read Write BufRead BufReader Cursor stdin stdout stderr Error Result read_to_string",
    "fmt": "Formatter Result Error Debug Display Write",
    "hash": "Hash",
    "process": "exit",
    "env": "args args_os",
    "collections": "HashMap BTreeMap HashSet",
    "string": "String",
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
})


def type_name(path):
    """Reduce an imported or qualified type to the spelling used in the IR."""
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
