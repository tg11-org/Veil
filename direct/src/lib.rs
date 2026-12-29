//! Finds direct paths to the other devices of a Veil group.
//!
//! The library does not depend on Windows, so that the tests can also run it
//! elsewhere. See docs/architecture/direct-paths.md.

pub mod agent;
pub mod net;
pub mod protocol;
pub mod wg;
