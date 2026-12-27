struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
fn main() {
    let values: Vec<Result<Trace, Trace>> = vec![
        Ok(Trace(1)), Ok(Trace(2)), Err(Trace(3)), Ok(Trace(4))
    ];
    let output: Result<Vec<Trace>, Trace> = values.into_iter().collect();
    println!("failed {}", output.is_err());
}
