//! What a device and the gateway say to each other. See
//! docs/protocols/direct-paths.md.

use std::io::{BufRead, BufReader, Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::time::Duration;

use anyhow::{Context, Result, ensure};
use serde::{Deserialize, Serialize};

use crate::net::Net;

pub const VERSION: u32 = 1;
pub const PORT: u16 = 7765;
const MAX_ANSWER: u64 = 256 * 1024;
const TIMEOUT: Duration = Duration::from_secs(2);

#[derive(Debug, Serialize)]
pub struct Question {
    pub version: u32,
    /// Where this device is in its home network.
    pub local: Vec<SocketAddr>,
    /// Keys of the devices that this one hears directly.
    pub heard: Vec<String>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Answer {
    pub version: u32,
    /// Seconds until the next question.
    pub interval: f64,
    pub devices: Vec<Device>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Device {
    pub key: String,
    pub addresses: Vec<Net>,
    pub endpoints: Vec<SocketAddr>,
    /// Seconds until both sides use the direct path. None while they must not.
    pub direct_in: Option<f64>,
}

pub fn connect(place: SocketAddr) -> Result<TcpStream> {
    TcpStream::connect_timeout(&place, TIMEOUT)
        .with_context(|| format!("the gateway does not offer direct paths ({place})"))
}

pub fn ask(stream: &TcpStream, question: &Question) -> Result<Answer> {
    stream.set_read_timeout(Some(TIMEOUT))?;
    stream.set_write_timeout(Some(TIMEOUT))?;
    let mut text = serde_json::to_string(question)?;
    text.push('\n');
    let mut writer = stream;
    writer.write_all(text.as_bytes())?;
    let mut line = String::new();
    BufReader::new(stream.take(MAX_ANSWER)).read_line(&mut line)?;
    let answer: Answer =
        serde_json::from_str(&line).context("the gateway sent no usable answer")?;
    ensure!(
        answer.version == VERSION,
        "the gateway uses version {} of the protocol; this program needs {VERSION}",
        answer.version
    );
    Ok(answer)
}
