"""PathBuf and Path across the checker, file APIs and the standalone host."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from rustinpeace import CompileError, compile_source


class PathValues(unittest.TestCase):
    def program(self, source):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "paths.py"
            path.write_bytes(compile_source(source).encode("utf-8"))
            run = subprocess.run([sys.executable, "-I", "-S", str(path)], cwd=td,
                                 capture_output=True, timeout=15)
            self.assertEqual((run.returncode, run.stderr), (0, b""))
            return run.stdout.decode("utf-8").splitlines()

    def test_parse_and_compare(self):
        self.assertEqual(self.program("""
            use std::path::{Path, PathBuf as Buffer};
            fn main() {
                let a = Buffer::from("a");
                let b = Buffer::from("b");
                println!("{} {} {} {}", a < b, a <= b, b > a, b >= a);
                let file = Path::new("dir/./.profile");
                let mut path = file.to_path_buf();
                println!("{} {:?}", path == Buffer::from("dir/.profile"), path.extension());
                path.set_extension("txt");
                println!("{:?} {:?}", path.file_name(), file.file_name());
                let single = Buffer::from("test");
                println!("[{}] {:?}", single.parent().unwrap().display(), single.file_stem());
            }
        """), ["true true true true", "true None", 'Some(".profile.txt") Some(".profile")',
               '[] Some("test")'])

    def test_files_in_temporary_directory(self):
        self.assertEqual(self.program("""
            use std::fs::{File, read_to_string};
            use std::io::Write;
            use std::path::PathBuf;
            fn main() -> std::io::Result<()> {
                let mut buf: PathBuf = Default::default();
                let output = &mut buf;
                output.push("notes.txt");
                {
                    let mut file = File::create(&buf)?;
                    writeln!(file, "{}", 123)?;
                }
                print!("{} {}", buf.display(), read_to_string(&buf)?);
                Ok(())
            }
        """), ["notes.txt 123"])

    def test_path_misuse(self):
        for body, expected in [
            ('let p=PathBuf::new(); p.push("x");', "E0596"),
            ('let p=PathBuf::new(); println!("{} {:?}", p.display(), std::fs::read(p));', "E0505"),
            ('let p=PathBuf::new(); let _q=p.join(1);', "E0308"),
            ('let p=PathBuf::new(); println!("{}",p);', "E0277"),
            ('let p=PathBuf::new(); let _f=std::fs::read(p); println!("{:?}",p);', "E0382"),
            ('let mut p=PathBuf::new(); let s=p.display(); p.clear(); println!("{}",s);', "E0502"),
        ]:
            with self.subTest(body=body):
                with self.assertRaises(CompileError) as error:
                    compile_source("use std::path::PathBuf; fn main(){" + body + "}")
                self.assertEqual(error.exception.code, expected)
