use rail_time::Time;

pub fn row(now: Time, at: Time, destination: &str) -> String {
    let label = at.label();
    if cfg!(feature = "compact") {
        return format!("{label} {destination}");
    }
    let wait = at.minutes - now.minutes;
    let status = if wait == 0 {
        "now".to_string()
    } else {
        format!("in {wait} min")
    };
    format!("{label}  {destination:<16}  {status}")
}
