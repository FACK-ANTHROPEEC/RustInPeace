//@ error: E0184
#[derive(Copy, Clone)]
struct Resource;
impl Drop for Resource {
    fn drop(&mut self) {}
}
fn main() {}
