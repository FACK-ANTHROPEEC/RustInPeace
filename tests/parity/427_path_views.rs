use std::path::{Path, PathBuf};

fn main() {
    let mut p = PathBuf::from("inputs");
    p.push("2026");
    p.push("stations.csv");
    let q = p.with_extension("tsv");
    println!("{} {}", p.is_relative(), q.file_name().unwrap().to_str().unwrap());
    println!("{:?} {:?}", p.extension(), p.file_stem());
    let a = p.parent().unwrap();
    println!("{:?} {}", a.file_name(), a.join("stations.csv") == p);
    let mut c = p.clone();
    c.set_file_name("other");
    println!("{} {:?}", c.set_extension("json"), c.file_name());
    println!("{:?}", p.file_name());
    while p.pop() { println!("parent {:?}", p.file_name()); }
    println!("empty [{}]", p.display());
    for s in [".", "..", ".env", "notes.", "abc.tar.gz", "dir/sub/.", ""] {
        let name = Path::new(s);
        println!("{:?} {:?} {:?}", name.file_name(), name.file_stem(), name.extension());
    }
}
