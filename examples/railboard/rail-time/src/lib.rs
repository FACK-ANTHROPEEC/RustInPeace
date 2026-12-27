//! Minutes since midnight. All source times are 24-hour HH:MM.
#[derive(Clone, Copy, Debug)]
pub struct Time {
    pub minutes: u32,
}

impl Time {
    pub fn parse(text: &str) -> Option<Time> {
        let (h, m) = text.split_once(':')?;
        if h.len() != 2 || m.len() != 2 || h.starts_with('+') || m.starts_with('+') {
            return None;
        }
        let hours = h.parse::<u32>().ok()?;
        let minutes = m.parse::<u32>().ok()?;
        if hours >= 24 || minutes >= 60 {
            return None;
        }
        Some(Time {
            minutes: hours * 60 + minutes,
        })
    }

    pub fn label(self) -> String {
        let h = self.minutes / 60;
        let m = self.minutes % 60;
        if cfg!(feature = "clock12") {
            let suffix = if h < 12 { "am" } else { "pm" };
            let hour = (h + 11) % 12 + 1;
            format!("{hour}:{m:02} {suffix}")
        } else {
            format!("{h:02}:{m:02}")
        }
    }
}

#[test]
fn rejects_out_of_range_times() {
    assert!(Time::parse("24:00").is_none());
    assert!(Time::parse("13:60").is_none());
    assert!(Time::parse("9:30").is_none());
    assert_eq!(Time::parse("00:00").unwrap().minutes, 0);
}
