use super::{parse_reading, summarize};

#[test]
fn signed_input() -> Result<(), String> {
    assert_eq!(parse_reading("-12")?, -12);
    assert!(parse_reading("12.0").is_err());
    Ok(())
}

#[test]
fn lower_median() {
    let mut data = [90, -1, 0, 5];
    assert_eq!(summarize(&mut data), Some((-1, 0, 90)));
    assert_eq!(data, [-1, 0, 5, 90]);
}

#[test]
fn empty_input() {
    let mut data: Vec<i32> = Vec::new();
    assert_eq!(summarize(&mut data), None);
}

#[test]
#[should_panic(expected = "no samples")]
fn require_sample() {
    let mut data: Vec<i32> = Vec::new();
    summarize(&mut data).expect("no samples");
}

#[test]
#[ignore = "longer input"]
fn all_equal() {
    let mut data = vec![7; 1000];
    assert_eq!(summarize(&mut data), Some((7, 7, 7)));
}
