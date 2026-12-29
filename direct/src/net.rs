//! An address with a prefix length, such as 10.77.0.0/24.

use std::fmt;
use std::net::IpAddr;
use std::str::FromStr;

use anyhow::{Context, Error, ensure};
use serde::Deserialize;

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Deserialize)]
#[serde(try_from = "String")]
pub struct Net {
    address: IpAddr,
    prefix: u8,
}

fn bits(address: IpAddr) -> (u128, u8) {
    match address {
        IpAddr::V4(address) => (u128::from(address.to_bits()) << 96, 32),
        IpAddr::V6(address) => (address.to_bits(), 128),
    }
}

impl Net {
    /// The address, if this is only one.
    pub fn single(&self) -> Option<IpAddr> {
        (self.prefix == bits(self.address).1).then_some(self.address)
    }

    pub fn contains(&self, address: IpAddr) -> bool {
        let ((own, _), (other, _)) = (bits(self.address), bits(address));
        let different = own ^ other;
        self.address.is_ipv4() == address.is_ipv4()
            && different.leading_zeros() >= u32::from(self.prefix)
    }
}

impl FromStr for Net {
    type Err = Error;

    fn from_str(text: &str) -> Result<Self, Error> {
        let (address, prefix) = text.split_once('/').context("no prefix length")?;
        let (address, prefix) = (address.parse()?, prefix.parse()?);
        ensure!(prefix <= bits(address).1, "the prefix is too long");
        Ok(Self { address, prefix })
    }
}

impl TryFrom<String> for Net {
    type Error = Error;

    fn try_from(text: String) -> Result<Self, Error> {
        text.parse()
            .with_context(|| format!("{text:?} is not a network"))
    }
}

impl fmt::Display for Net {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        write!(f, "{}/{}", self.address, self.prefix)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn contains_only_its_own_addresses() {
        let net = |text: &str| text.parse::<Net>().unwrap();
        let ip = |text: &str| text.parse::<IpAddr>().unwrap();
        assert!(net("0.0.0.0/0").contains(ip("10.77.0.2")));
        assert!(!net("0.0.0.0/0").contains(ip("fd77::2")));
        assert!(net("10.77.0.0/24").contains(ip("10.77.0.255")));
        assert!(!net("10.77.0.0/24").contains(ip("10.77.1.0")));
        assert!(net("fd77::/64").contains(ip("fd77::2")));
        assert!(!net("fd77::2/128").contains(ip("fd77::3")));
        assert_eq!(net("10.77.0.2/32").single(), Some(ip("10.77.0.2")));
        assert_eq!(net("10.77.0.0/31").single(), None);
        for bad in ["10.77.0.2", "10.77.0.2/33", "x/1", "fd77::/129", "/", ""] {
            assert!(bad.parse::<Net>().is_err(), "{bad}");
        }
    }
}
