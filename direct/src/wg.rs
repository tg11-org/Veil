//! Reads and changes a running tunnel with WireGuard's own `wg` program.

use std::collections::BTreeMap;
use std::io::Read;
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::thread;
use std::time::{Duration, Instant};

use anyhow::{Context, Result, bail};

use crate::net::Net;

const TIMEOUT: Duration = Duration::from_secs(5);

#[derive(Debug, Clone, Default)]
pub struct Peer {
    pub allowed: Vec<Net>,
    pub received: u64,
}

pub struct Wg {
    pub program: PathBuf,
    pub tunnel: String,
}

/// Runs a program without a window, and ends it when it hangs.
pub fn run(command: &mut Command) -> Result<String> {
    let name = command.get_program().to_string_lossy().into_owned();
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        command.creation_flags(CREATE_NO_WINDOW);
    }
    let mut child = command
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .with_context(|| format!("cannot run {name}"))?;
    let read = |pipe: Option<Box<dyn Read + Send>>| {
        thread::spawn(move || {
            let mut bytes = Vec::new();
            if let Some(mut pipe) = pipe {
                let _ = pipe.read_to_end(&mut bytes);
            }
            String::from_utf8_lossy(&bytes).into_owned()
        })
    };
    let output = read(child.stdout.take().map(|pipe| Box::new(pipe) as _));
    let errors = read(child.stderr.take().map(|pipe| Box::new(pipe) as _));
    let started = Instant::now();
    let status = loop {
        if let Some(status) = child.try_wait()? {
            break status;
        }
        if started.elapsed() > TIMEOUT {
            let _ = child.kill();
            let _ = child.wait();
            bail!("{name} did not finish");
        }
        thread::sleep(Duration::from_millis(5));
    };
    let errors = errors.join().unwrap_or_default();
    if !status.success() {
        bail!("{name} failed: {}", errors.trim());
    }
    Ok(output.join().unwrap_or_default())
}

impl Wg {
    pub fn tunnels(&self) -> Result<Vec<String>> {
        let names = run(Command::new(&self.program).args(["show", "interfaces"]))?;
        Ok(names.split_whitespace().map(str::to_owned).collect())
    }

    fn show(&self, what: &str) -> Result<String> {
        run(Command::new(&self.program).args(["show", &self.tunnel, what]))
    }

    /// Not "dump", because that includes the private key.
    pub fn peers(&self) -> Result<BTreeMap<String, Peer>> {
        parse_peers(&self.show("allowed-ips")?, &self.show("transfer")?)
    }

    pub fn listen_port(&self) -> Result<u16> {
        let port = self.show("listen-port")?;
        port.trim().parse().context("the tunnel has no port")
    }

    pub fn set(&self, arguments: &[String]) -> Result<()> {
        run(Command::new(&self.program)
            .args(["set", &self.tunnel])
            .args(arguments))
        .map(drop)
    }
}

fn parse_peers(allowed: &str, transfer: &str) -> Result<BTreeMap<String, Peer>> {
    let mut peers = BTreeMap::new();
    for line in allowed.lines() {
        let (key, nets) = line.split_once('\t').context("unexpected output of wg")?;
        let nets = nets.split_whitespace().filter(|net| *net != "(none)");
        let peer = Peer {
            allowed: nets.map(str::parse).collect::<Result<_>>()?,
            received: 0,
        };
        peers.insert(key.to_owned(), peer);
    }
    for line in transfer.lines() {
        let mut fields = line.split('\t');
        // A peer that was added between the two commands has no entry yet.
        if let Some(peer) = fields.next().and_then(|key| peers.get_mut(key)) {
            let received = fields.next().context("unexpected output of wg")?;
            peer.received = received.parse()?;
        }
    }
    Ok(peers)
}

/// The form of a WireGuard key in base64.
pub fn is_key(text: &str) -> bool {
    text.len() == 44
        && text.ends_with('=')
        && text[..43]
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'+' || b == b'/')
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_the_output_of_wg() {
        let peers = parse_peers(
            "A=\t0.0.0.0/0 ::/0\nB=\t(none)\n",
            "A=\t100\t200\nB=\t5\t6\nC=\t7\t8\n",
        )
        .unwrap();
        assert_eq!(peers.len(), 2);
        assert_eq!((peers["A="].allowed.len(), peers["A="].received), (2, 100));
        assert_eq!((peers["B="].allowed.len(), peers["B="].received), (0, 5));
        assert!(parse_peers("nonsense", "").is_err());
        assert!(parse_peers("", "").unwrap().is_empty());
    }

    #[test]
    fn only_keys_reach_the_command_line() {
        assert!(is_key("xTIBA5rboUvnH4htodjb6e697QjLERt1NAB4mZqp8Dg="));
        assert!(!is_key("--help"));
        assert!(!is_key("xTIBA5rboUvnH4htodjb6e697QjLERt1NAB4mZqp8 g="));
        assert!(!is_key("ééééééééééééééééééééé="));
    }
}
