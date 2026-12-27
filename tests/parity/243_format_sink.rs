use std::fmt::Write;

fn main() {
    let mut out = String::new();
    write!(&mut out, "{1} {0} {c:>4}", 2, 1, c = "x").unwrap();
    writeln!(out, " len={}", out.len()).unwrap();
    print!("{out}");
}
