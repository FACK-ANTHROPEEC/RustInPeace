const N: usize = 4;

fn main() {
    let name = "汉字🦀hello";
    let width = 7;
    let prec = 3;
    println!("|{name:=>width$.prec$}|{name:🤍^8.2}|{N} {n:0N$}", n = 42);
    println!("{:.*} {:.*} {1:.0$}", 2, 3.1415, 3, name);
    println!("{{{1:>8}}} {{}} {0:o}", 64, "tea");
}
