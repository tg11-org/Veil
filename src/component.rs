//! Runs component programs and reads their JSON output.
//!
//! The process boundary is the interface between repositories. See
//! docs/protocols/component-contract.md.

use std::path::PathBuf;
use std::process::{Command, Stdio};

use anyhow::{Context, Result, bail, ensure};
use serde::{Deserialize, Serialize};
use serde_json::Value;

pub const CONTRACT_VERSION: u32 = 1;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Component {
    Cloak,
    Relay,
    Umbra,
    Mist,
}

impl Component {
    pub const ALL: [Self; 4] = [Self::Cloak, Self::Relay, Self::Umbra, Self::Mist];

    pub fn id(self) -> &'static str {
        match self {
            Self::Cloak => "cloak",
            Self::Relay => "relay",
            Self::Umbra => "umbra",
            Self::Mist => "mist",
        }
    }

    pub fn program(self) -> &'static str {
        match self {
            Self::Cloak => "veil-cloak",
            Self::Relay => "veilrelay",
            Self::Umbra => "veil-umbra",
            Self::Mist => "veil-mist",
        }
    }
}

#[derive(Debug, Deserialize, Serialize)]
pub struct Reply {
    pub contract_version: u32,
    pub component: String,
    pub ok: bool,
    pub data: Value,
}

/// Runs a component with `--json`. `Ok(None)` means it is not installed.
pub fn call(component: Component, args: &[&str]) -> Result<Option<Reply>> {
    let name = component.program();
    let program = match std::env::var_os("VEIL_COMPONENT_DIR") {
        Some(dir) => PathBuf::from(dir).join(name),
        None => PathBuf::from(name),
    };
    let output = Command::new(program)
        .arg("--json")
        .args(args)
        .stdin(Stdio::null())
        .output();
    let output = match output {
        Ok(output) => output,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(error) => return Err(error).with_context(|| format!("cannot run {name}")),
    };
    let reply: Reply = match serde_json::from_slice(&output.stdout) {
        Ok(reply) => reply,
        Err(_) => bail!(
            "{name} did not return a valid reply ({}): {}",
            output.status,
            String::from_utf8_lossy(&output.stderr).trim()
        ),
    };
    ensure!(
        reply.contract_version == CONTRACT_VERSION,
        "{name} speaks contract version {}, but this veilctl needs {CONTRACT_VERSION}",
        reply.contract_version
    );
    ensure!(
        reply.component == component.id(),
        "{name} identified itself as {:?}",
        reply.component
    );
    // A program that crashed after printing must not count as a success.
    ensure!(
        reply.ok == output.status.success(),
        "{name} returned a result that contradicts its exit status ({})",
        output.status
    );
    Ok(Some(reply))
}
