# From Rust to standalone Python

These commands show the complete output for the same file in two build modes.

```sh
python -m rustinpeace --emit python examples/fib.rs
python -m rustinpeace --emit python -O examples/fib.rs
```

The generated file contains the runtime definitions it uses, the program
itself and an entry guard. The guard sets up UTF-8 streams before invoking
the entry point. Importing a generated module leaves the caller's streams
alone. Runtime helper names and temporary numbers are implementation details.

## A small translation

```rust
fn add(a: i32, b: i32) -> i32 { a + b }
fn main() { println!("{}", add(1, 2)); }
```

With the default checks, this is the generated function for the first
line when compiling the snippet with `compile_source`.

```python
def add(a: int, b: int) -> int:
    return _rp_iadd_w(a, b, 32, True, '<source>:1:33')
```

The width is 32 bits, the signed flag is true and the source position is
used in overflow panics. A release build can specialize the same operation.

```python
def add(a: int, b: int) -> int:
    return _rp_narrow_i32((a) + (b))
```

`_rp_narrow_i32` wraps the result back into the signed 32-bit range.
The backend emits this helper once when needed. Unsigned additions can use
a mask directly. Select release mode **when translating**. Running a debug
script with Python's `-O` flag does not recompile Rust expressions.

## Representations

| Rust | Python in the generated program |
| --- | --- |
| Integer, `bool`, `char`, `f64` | `int`, `bool`, one-character `str`, `float`. Width and signedness come from the type checker. Selected `f32` operations round to single precision |
| `String`, `&str` | Unicode strings. Rust byte lengths and string range boundaries use UTF-8 |
| Arrays and `Vec<T>` | Lists. Array length is a type constraint. Repeating a vector element uses clone semantics |
| `&v[1..3]`, `&mut v[..]` | A slice view can point into another collection. A write through the mutable view updates its backing storage |
| `HashMap`, `BTreeMap` | Runtime map objects. Tree iteration uses structural comparison keys |
| `Some(x)`, `None`, `Ok(x)`, `Err(e)` | `_RpSome(x)`, `None`, `_RpOk(x)`, `_RpErr(e)`. The wrapper distinguishes `Some(None)` from `None` |
| Structs and enum variants | Generated classes with fields and constructors. Derived traits supply selected value operations |
| `&mut x`, `&mut v[i]`, `&mut pair.0` | A shared storage cell or a reference object with a readable and writable slot. Direct access to a scalar can still be a Python local |
| `impl` blocks and trait methods | Python functions attached to generated classes. Trait names participate in method selection. Most type parameters disappear after checking |

Taking the address of `t` in this program makes the backend allocate a cell.
Replacing the string in that cell is visible through both names.

```rust
fn main() {
    let mut t = String::from("hello");
    t.push_str("!");
    let s = &mut t;
    s.push_str("x");
    println!("{}", s);
}
```

```python
def main():
    t = [_rp_to_string('hello')]
    _rp_string_push(t, '!')
    s = t
    _rp_string_push(s, 'x')
    print(str(s[0]), end='\n', file=_rp_sys.stdout)
```

## Evaluation and control flow

| Construct | Lowering |
| --- | --- |
| `a / b`, `a % b` for integers | Truncate toward zero and use the dividend's sign for the remainder. Check zero and signed minimum divided by negative one |
| `a[i] = f()` | Evaluate the right side before the destination. Materialize side effects once and check bounds |
| `a && b`, `a \|\| b` | Keep statements needed for the second operand on the branch where it is evaluated |
| `if`, `match`, `loop { break value; }` | Branches or a Python loop with temporaries for expression results. Guards run after their patterns match |
| `let Some(x) = value else { return; };` | Test the pattern once, take the failure branch or bind the payload |
| `value?` | Test for `None` or `_RpErr`, return early on failure and extract the success payload |
| Closure with captures | Nested Python function. Capture mode controls when to move a value or share its storage |
| Iterator adapters | Lazy helpers compose until a consumer requests elements. User iterators bridge `Option<Item>` to Python iteration |
| `println!`, `format!`, `write!` | A checked format plan records argument order and formatting options. Simple output may use `print` and `str` directly |
| `Drop` | Generated cleanup follows typed ownership slots. Moving a value can clear the old slot. `try/finally` handles early exits |
| `panic!`, failing assertions, invalid indexing | Runtime diagnostics and exit status 101 for an uncaught panic |

## What disappears after checking?

Module lookup, trait bounds, borrow conflicts and pattern exhaustiveness are
checked before code generation. Compile-time constants and included assets
can be embedded directly in the script. Copying, cloning, moving values that
need cleanup and mutating through references can change the emitted code.

Use `python -m rustinpeace explain E0382` for an ownership diagnostic.
[Compatibility notes](COMPATIBILITY.md) document limitations, including
temporary lifetimes, generic arithmetic and differences in runtime behaviour.
[The development guide](DEVELOPMENT.md) maps these steps to source files.
