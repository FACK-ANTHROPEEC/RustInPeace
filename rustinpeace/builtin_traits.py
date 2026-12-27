"""Structural obligations shared by the checker and public HIR resolver."""
from .checker_types import (
    array_parts, is_float, is_fn_type, is_int, is_tuple, slice_elem,
    tuple_elems, type_head, unknown,
)
from .types import is_mut_ref, is_ref, strip_ref_once

DERIVABLE = frozenset(("Debug", "Clone", "Copy", "Eq", "PartialEq", "Ord",
                       "PartialOrd", "Hash", "Default"))
STRUCTURAL = (DERIVABLE - {"Default"}) | {"Display"}
SUPERTRAITS = {
    "Copy": ("Clone",),
    "Eq": ("PartialEq",),
    "Ord": ("Eq", "PartialOrd", "PartialEq"),
    "PartialOrd": ("PartialEq",),
}


def supports(ty, bound, structs, enums, params=None, impls=None):
    """Decide a built-in bound on one concrete type or bounded type variable.

    Nominal types have already had their fields validated on declaration.
    At a use site, apply derive's conditional bounds to the type arguments.
    There is no need to instantiate fields around a recursive type again.
    """
    if not ty or bound not in STRUCTURAL:
        return False

    def child(t):
        return supports(t, bound, structs, enums, params, impls)

    if params is not None and ty in params:
        return any(trait == bound or bound in SUPERTRAITS.get(trait, ()) for trait in params[ty])
    if is_ref(ty):
        if bound in ("Copy", "Clone"):
            return not is_mut_ref(ty)
        return child(strip_ref_once(ty))
    if unknown(ty) or ty == "!":
        return bound != "Copy"
    if is_int(ty) or ty in ("bool", "char"):
        return True
    if is_float(ty):
        return bound not in ("Hash", "Eq", "Ord")
    if ty == "()":
        return bound != "Display"
    if ty == "str":
        # An unadorned str is also the checker's type of a literal.
        return True
    if ty in ("String", "Cow<str>"):
        return bound != "Copy"
    if is_fn_type(ty):
        return bound != "Display"
    if is_tuple(ty):
        return bound != "Display" and all(child(t) for t in tuple_elems(ty))
    array = array_parts(ty)
    if array:
        return bound != "Display" and child(array[0])
    elem = slice_elem(ty)
    if elem:
        return bound not in ("Copy", "Clone", "Display") and child(elem)
    name, args = type_head(ty)
    if impls and name in impls.get(bound, {}):
        methods = impls[bound][name]
        method = next(iter(methods.values()), None)
        if method and args:
            return all(supports(arg, constraint, structs, enums, params, impls)
                       if constraint in STRUCTURAL else type_head(arg)[0] in impls.get(constraint, {})
                       for arg, formal in zip(args, method.tparams or ())
                       for constraint in formal.bounds)
        return True
    if name in structs or name in enums:
        derives = structs.get(name, ()) or enums.get(name, ())
        return bound in derives and all(child(t) for t in args or ())
    if name in ("io::Error", "std::io::Error", "Error", "fmt::Error"):
        return bound in ("Debug", "Display")
    if name in ("Iter", "Peekable", "Fuse", "Once") and args:
        return bound == "Debug" or bound == "Clone" and child(args[0])
    if name == "Chars":
        return bound in ("Clone", "Debug")
    if name in ("File", "BufReader", "Stdin", "Stdout", "Stderr"):
        return bound == "Debug"
    if name == "std::path::Display":
        return bound in ("Debug", "Display")
    if name in ("OsStr", "Path"):
        return bound not in ("Copy", "Clone", "Display")
    if name in ("OsString", "PathBuf"):
        return bound not in ("Display", "Copy")
    if name in ("Box", "Vec", "VecDeque", "HashMap", "HashSet", "BTreeMap", "Result", "Option",
                "Range", "RangeInclusive", "Reverse", "Cursor") and args:
        if bound == "Copy" and name not in ("Option", "Result", "Reverse"):
            return False
        if bound == "Display" and name != "Box":
            return False
        if name in ("HashMap", "HashSet") and bound in ("Hash", "Ord", "PartialOrd"):
            return False
        if name in ("Range", "RangeInclusive", "Cursor") and bound in ("Ord", "PartialOrd"):
            return False
        return all(child(t) for t in args)
    return False
