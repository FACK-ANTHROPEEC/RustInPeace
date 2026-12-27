//! A Unicode word concordance. Each line appears once per word.
mod words;
pub use words::{index, Index};

use std::{fs, io};

/// With no path or a single dash, consume standard input.
pub fn read_input() -> Result<String, String> {
    let path = std::env::args().nth(1).unwrap_or_else(|| String::from("-"));
    if path == "-" {
        io::read_to_string(io::stdin()).map_err(|err| format!("stdin: {err}"))
    } else {
        fs::read_to_string(&path).map_err(|err| format!("{path}: {err}"))
    }
}
