//! The agent for a device of the tests, which is not a real Windows PC.
//!
//! Arguments: wg program, tunnel, gateway address, own address, place in the
//! home network, where to ask, and the file for the state. It never ends by
//! itself, and does not check what lies behind the device.

use std::collections::BTreeMap;
use std::fs;
use std::net::{IpAddr, SocketAddr, UdpSocket};
use std::sync::mpsc;
use std::time::Instant;

use anyhow::{Context, Result};
use veil_direct::agent::{Agent, State, System};
use veil_direct::protocol::{self, Answer, Question};
use veil_direct::wg::{Peer, Wg};

struct Test {
    wg: Wg,
    own: IpAddr,
    local: SocketAddr,
    place: SocketAddr,
    file: String,
}

impl System for Test {
    fn now(&self) -> Instant {
        Instant::now()
    }

    fn peers(&mut self) -> Result<BTreeMap<String, Peer>> {
        self.wg.peers()
    }

    fn set(&mut self, arguments: &[String]) -> Result<()> {
        self.wg.set(arguments)
    }

    fn own_addresses(&mut self) -> Result<Vec<IpAddr>> {
        Ok(vec![self.own])
    }

    fn local_endpoints(&mut self) -> Result<Vec<SocketAddr>> {
        // Only while the device has this address, so that a test can move it.
        let here = UdpSocket::bind((self.local.ip(), 0)).is_ok();
        Ok(here.then_some(self.local).into_iter().collect())
    }

    fn is_isolated(&mut self) -> bool {
        true
    }

    fn tunnel_restarted(&mut self) {}

    fn ask(&mut self, question: &Question) -> Result<Answer> {
        protocol::ask(&protocol::connect(self.place)?, question)
    }

    fn save(&mut self, state: &State) -> Result<()> {
        Ok(fs::write(&self.file, serde_json::to_string(state)?)?)
    }

    fn log(&mut self, message: &str) {
        println!("{message}");
    }
}

fn main() -> Result<()> {
    let arguments: Vec<String> = std::env::args().skip(1).collect();
    let [program, tunnel, gateway, own, local, place, file] = <[String; 7]>::try_from(arguments)
        .ok()
        .context("7 arguments")?;
    let state = fs::read_to_string(&file).ok();
    let state = state.and_then(|text| serde_json::from_str(&text).ok());
    let system = Test {
        wg: Wg {
            program: program.into(),
            tunnel,
        },
        own: own.parse()?,
        local: local.parse()?,
        place: place.parse()?,
        file,
    };
    let (_stop, stopped) = mpsc::channel();
    Agent::new(system, gateway.parse()?, state.unwrap_or_default()).run(&stopped);
    Ok(())
}
