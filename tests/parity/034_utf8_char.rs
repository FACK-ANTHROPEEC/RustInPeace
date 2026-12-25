//@ args:
//@ stdin:
// UTF-8: str len/indexing/slicing are byte-based; chars are Unicode scalar values.
fn main() {
    let s = "héllo wörld";
    println!("len={} chars={}", s.len(), s.chars().count());
    let b = s.as_bytes();
    println!("b0={} b1={} b2={}", b[0], b[1], b[2]);
    let e = "é";
    println!("e_len={} first={} second={}", e.len(), &e[0..2], &e[2..2]);
    let mid = &s[0..3];
    println!("mid={} rest={}", mid, &s[3..]);
    println!("find={:?} rfind={:?}", s.find("l"), s.rfind('o'));
    for (i, c) in "aé".char_indices() {
        println!("{} {}", i, c);
    }
    let c = 'ß';
    println!("{} {} {} {}", c as u32, c.len_utf8(), c.is_alphabetic(), c.is_ascii());
    let ch = char::from_u32(65).unwrap();
    println!("{} {:?}", ch, char::from_digit(16, 16));
    let st: String = String::from('中');
    println!("{} {}", st, st.len());
    let mut out = String::new();
    out.push('é');
    out.push_str("!");
    println!("{} {}", out, out.chars().rev().collect::<String>());
}
