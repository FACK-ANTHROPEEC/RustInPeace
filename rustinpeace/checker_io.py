"""The subset of std::io and std::fs supported by the standalone runtime."""
from .checker_types import array_parts, base, slice_elem, type_head
from .types import is_mut_ref, is_ref, strip_all_refs
from .places import place_of


_READERS = {"File", "Stdin", "StdinLock", "BufReader", "Cursor"}
_WRITERS = {"File", "Stdout", "Stderr"}
_ERRORS = {"io::Error", "std::io::Error", "Error"}
_PATH_INPUTS = ("String", "str", "OsString", "OsStr", "Path", "PathBuf")
_PATH_METHODS = {
    "display": "&std::path::Display", "to_str": "Option<&str>", "to_path_buf": "PathBuf",
    "parent": "Option<&Path>", "file_name": "Option<&OsStr>", "file_stem": "Option<&OsStr>",
    "extension": "Option<&OsStr>", "as_os_str": "&OsStr", "join": "PathBuf",
    "with_extension": "PathBuf", "with_file_name": "PathBuf",
    "is_absolute": "bool", "is_relative": "bool", "is_file": "bool",
    "is_dir": "bool", "exists": "bool",
}
_PATH_BUF_METHODS = {
    "push": "()", "pop": "bool", "clear": "()", "as_path": "&Path",
    "set_extension": "bool", "set_file_name": "()",
}
_HANDLES = {"stdin": "Stdin", "stdout": "Stdout", "stderr": "Stderr"}


def _byte_slice(t):
    array = array_parts(t)
    return slice_elem(t) == "u8" or (array and array[0] == "u8")


class IoMixin:
    def _io_trait(self, trait, name, rt, span):
        imports = {local for local, path in self.uses.items() if path == ("std", "io", trait)}
        if not imports:
            self.no_method(name, rt, span)
        self.mark_imports(*imports)

    def _bytes_argument(self, arg, *, borrowed=False, string=False):
        t = self.check_expr(arg, hint="&[u8]" if borrowed else None)
        bt = base(t)
        if not (_byte_slice(bt) or bt == "Vec<u8>" or string and bt in ("str", "String")):
            self.type_mismatch("&[u8]", t, arg.span)
        if borrowed:
            if not is_ref(t):
                self.type_mismatch("&[u8]", t, arg.span)
        else:
            self.move_if_needed(arg)
        return t

    def _path_argument(self, arg, *, borrowed=False, filename=False):
        ty = self.check_expr(arg)
        inner = strip_all_refs(ty)
        if borrowed and inner != "str" and not is_ref(ty):
            self.type_mismatch("&impl AsRef<OsStr>", ty, arg.span)
        if inner not in _PATH_INPUTS or (filename and inner in ("Path", "PathBuf")):
            self.type_mismatch("impl AsRef<OsStr>" if filename else "impl AsRef<Path>", ty, arg.span)
        self.move_if_needed(arg)

    def _check_path_method(self, e, recv, name, args, rt):
        if rt == "OsStr":
            if name != "to_str":
                self.no_method(name, rt, e.span)
            self._arity(0, args, e, "method `to_str`")
            e.call_kind = "os_str"
            return "Option<&str>"
        buf = rt == "PathBuf" and name in _PATH_BUF_METHODS
        result = (_PATH_BUF_METHODS if buf else _PATH_METHODS).get(name)
        if result is None:
            self.no_method(name, rt, e.span)
        takes_path = name in ("push", "join")
        self._arity(int(takes_path or name.endswith(("_file_name", "_extension"))),
                    args, e, f"method `{name}`")
        if buf and name != "as_path":
            self.require_mut_borrow(recv)
        if args:
            self._path_argument(args[0], filename=not takes_path)
        e.call_kind = "path_method"
        return result

    def _check_io_call(self, path, args, e):
        name = path[-1]
        if path in (("std", "path", "PathBuf", "new"), ("std", "path", "PathBuf", "from"),
                    ("std", "path", "Path", "new")):
            view = path[-2] == "Path"
            self._arity(int(view or name == "from"), args, e, f"function `{'::'.join(path)}`")
            if args:
                self._path_argument(args[0], borrowed=view)
            e.call_kind = "path_new"
            return "&Path" if view else "PathBuf"
        if path[:-1] == ("std", "io") and name in _HANDLES:
            self._arity(0, args, e, f"function `std::io::{name}`")
            e.call_kind = name
            return _HANDLES[name]
        if path == ("std", "io", "Write", "flush"):
            self._arity(1, args, e, "function `Write::flush`")
            target = self.check_expr(args[0])
            if not is_mut_ref(target) or base(target) not in _WRITERS:
                self.type_mismatch("&mut impl Write", target, args[0].span)
            e.call_kind = "io_flush"
            return "Result<(),io::Error>"
        if path == ("std", "io", "Cursor", "new"):
            self._arity(1, args, e, "function `Cursor::new`")
            t = self._bytes_argument(args[0], string=True)
            e.call_kind = "io_cursor"
            return f"Cursor<{t}>"
        if path in (("std", "io", "read_to_string"), ("std", "io", "BufReader", "new")):
            self._arity(1, args, e, f"function `{'::'.join(path)}`")
            t = self.check_expr(args[0])
            rt = base(t)
            if type_head(rt)[0] not in _READERS and not _byte_slice(rt):
                self.type_mismatch("impl Read", t, args[0].span)
            self.move_if_needed(args[0])
            if name == "new":
                e.call_kind = "io_buf_reader"
                return f"BufReader<{t}>"
            e.call_kind = "io_read_to_string"
            return "Result<String,io::Error>"
        file = path[:-1] == ("std", "fs", "File") and name in ("open", "create")
        fs = path[:-1] == ("std", "fs") and name in ("read", "read_to_string", "write")
        if not (file or fs):
            return None
        self._arity(2 if name == "write" else 1, args, e, f"function `{'::'.join(path)}`")
        self._path_argument(args[0])
        if name == "write":
            self._bytes_argument(args[1], string=True)
        e.call_kind = ("file_" if file else "fs_") + name
        result = {"read": "Vec<u8>", "read_to_string": "String", "write": "()"}.get(name, "File")
        return f"Result<{result},io::Error>"

    def _check_io_method(self, e, recv, name, args, rt):
        head, _ = type_head(rt)
        if rt in ("Path", "PathBuf", "OsStr"):
            return self._check_path_method(e, recv, name, args, rt)
        byte_vec = head == "Vec" and name in ("write_all", "flush")
        byte_slice = rt == "[u8]" and name in ("read_to_string", "read_line", "read_to_end", "lines")
        if head not in _READERS | _WRITERS | _ERRORS and not (byte_vec or byte_slice):
            return None
        e.call_kind = "builtin"
        if rt == "Stdin" and name == "lock":
            self._arity(0, args, e, "method `lock`")
            return "StdinLock"
        if head in _READERS or byte_slice:
            if name in ("read_to_end", "read_to_string", "read_line"):
                self._arity(1, args, e, f"method `{name}`")
                if name == "read_line" and rt == "File":
                    self.no_method(name, rt, e.span)
                if name != "read_line" or rt != "Stdin":
                    self._io_trait("BufRead" if name == "read_line" else "Read", name, rt, e.span)
                    if byte_slice:
                        # Read for &[u8] advances the binding to a shorter
                        # subslice. No write to the borrowed memory occurs.
                        place = place_of(recv)
                        if place:
                            self.borrow_mut(place.root, recv.span, path=place.path)
                    else:
                        self.require_mut_borrow(recv)
                t = self.check_expr(args[0])
                if name == "read_to_end":
                    if not is_mut_ref(t):
                        self.type_mismatch("&mut Vec<u8>", t, args[0].span)
                    self._require_byte_vec(base(t), args[0].span, "&mut Vec<u8>")
                elif t != "&mut String":
                    self.type_mismatch("&mut String", t, args[0].span)
                e.reader_slice = byte_slice
                return "Result<usize,io::Error>"
            if name in ("lines", "bytes"):
                self._arity(0, args, e, f"method `{name}`")
                if name == "lines" and rt == "File":
                    self.no_method(name, rt, e.span)
                if name != "lines" or rt != "Stdin":
                    self._io_trait("BufRead" if name == "lines" else "Read", name, rt, e.span)
                e.by_value = True
                e.io_iterator = True
                item = "String" if name == "lines" else "u8"
                return f"Iter<Result<{item},io::Error>>"
        if (head in _WRITERS or byte_vec) and name in ("write_all", "flush"):
            self._arity(int(name == "write_all"), args, e, f"method `{name}`")
            self._io_trait("Write", name, rt, e.span)
            self.require_mut_borrow(recv)
            if byte_vec:
                self._require_byte_vec(rt, recv.span)
            if args:
                self._bytes_argument(args[0], borrowed=True)
            return "Result<(),io::Error>"
        if rt in _ERRORS and name in ("raw_os_error", "to_string"):
            self._arity(0, args, e, f"method `{name}`")
            return "Option<i32>" if name == "raw_os_error" else "String"
        self.no_method(name, rt, e.span)
