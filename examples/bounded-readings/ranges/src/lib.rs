//! Restrict a batch of readings to a symmetric or non-negative range.
#![no_std]

extern crate alloc;
use alloc::vec::Vec;
use core::cmp::{max, min};

pub trait Transform<T> {
    type Output;
    fn apply(&self, sample: T) -> Self::Output;
}

pub struct Limits {
    pub ceiling: i32,
}

impl Transform<i32> for Limits {
    type Output = i32;
    fn apply(&self, sample: i32) -> i32 {
        #[cfg(feature = "signed")]
        let floor = -self.ceiling;
        #[cfg(not(feature = "signed"))]
        let floor = 0;
        max(floor, min(sample, self.ceiling))
    }
}

pub fn convert<T>(op: &T, readings: &[i32]) -> Vec<T::Output>
where
    T: Transform<i32>,
{
    let mut out = Vec::new();
    for &n in readings {
        out.push(op.apply(n));
    }
    out
}

#[macro_export]
macro_rules! limit {
    ($top:expr, $samples:expr $(,)?) => {
        $crate::convert(&$crate::Limits { ceiling: $top }, $samples)
    };
}
