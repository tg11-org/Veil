//! Decides when a device is reached directly.
//!
//! For each other device, the agent adds a second WireGuard peer to the
//! tunnel. That peer gets the device's tunnel address only while both sides
//! hear each other. At all other times the address belongs to the gateway, so
//! traffic takes the normal way.

use std::collections::{BTreeMap, BTreeSet};
use std::hash::{BuildHasher, Hasher, RandomState};
use std::net::{IpAddr, SocketAddr};
use std::sync::mpsc::{Receiver, RecvTimeoutError};
use std::time::{Duration, Instant};

use anyhow::{Context, Result};

use crate::protocol::{Answer, Device, Question, VERSION};
use crate::wg::{Peer, is_key};

/// For each endpoint. WireGuard repeats a handshake after 5 seconds.
const ATTEMPT: Duration = Duration::from_secs(6);
/// Without the gateway, nobody says who is still in the group.
const LEASE: Duration = Duration::from_secs(10);
const MAX_DEVICES: usize = 64;
const MAX_ENDPOINTS: usize = 8;

/// Everything outside of the agent.
pub trait System {
    fn now(&self) -> Instant;
    /// The peers of the running tunnel. An error means that it is down.
    fn peers(&mut self) -> Result<BTreeMap<String, Peer>>;
    /// Runs `wg set TUNNEL` with these arguments.
    fn set(&mut self, arguments: &[String]) -> Result<()>;
    fn own_addresses(&mut self) -> Result<Vec<IpAddr>>;
    /// Where others in the same home can reach this device. The first one is
    /// the address that it most likely uses itself.
    fn local_endpoints(&mut self) -> Result<Vec<SocketAddr>>;
    /// Whether direct packets can reach only this device, and nothing behind it.
    fn is_isolated(&mut self) -> bool;
    /// The tunnel was started again, so earlier checks no longer count.
    fn tunnel_restarted(&mut self);
    fn ask(&mut self, question: &Question) -> Result<Answer>;
    /// Keeps the state for the next start, in case this program is killed.
    fn save(&mut self, state: &State) -> Result<()>;
    fn log(&mut self, message: &str);
}

/// The peers that the agent added, and whether each device is reached directly.
#[derive(Debug, Clone, Default, PartialEq, serde::Serialize, serde::Deserialize)]
pub struct State {
    pub added: BTreeSet<String>,
    pub direct: BTreeMap<IpAddr, bool>,
}

struct Path {
    addresses: Vec<IpAddr>,
    tries: usize,
    tried: Option<Instant>,
    received: u64,
    last: Option<Instant>,
    heard: bool,
    direct: bool,
    switch: Option<Instant>,
}

pub struct Agent<S> {
    pub system: S,
    gateway: IpAddr,
    interval: Duration,
    paths: BTreeMap<String, Path>,
    last_answer: Option<Instant>,
    /// The main address in the home network, to notice when it is lost.
    home: Option<IpAddr>,
    state: State,
    problem: Option<String>,
}

/// Part of the interval until the next round, between 0.75 and 1.
///
/// Two devices that lose each other do so at the same moment, and would then
/// also try again at the same moments. When both sides of WireGuard start a
/// handshake at once, each drops the answer of the other, so they would never
/// connect.
fn jitter() -> f64 {
    let random = RandomState::new().build_hasher().finish();
    0.75 + f64::from((random % 1000) as u32) / 4000.0
}

fn words(words: &[&str]) -> Vec<String> {
    words.iter().map(ToString::to_string).collect()
}

impl<S: System> Agent<S> {
    /// `state` is from the last run. Peers that it left behind are removed.
    pub fn new(system: S, gateway: IpAddr, state: State) -> Self {
        Self {
            system,
            gateway,
            interval: Duration::from_secs(2),
            paths: BTreeMap::new(),
            last_answer: None,
            home: None,
            state: State {
                added: state.added,
                direct: BTreeMap::new(),
            },
            problem: None,
        }
    }

    /// Works until told to stop, and then removes all direct peers.
    pub fn run(&mut self, stop: &Receiver<()>) {
        loop {
            let due = self.system.now() + self.interval.mul_f64(jitter());
            self.step();
            loop {
                let switches = self.paths.values().filter_map(|path| path.switch);
                let next = switches.min().map_or(due, |switch| switch.min(due));
                let wait = next.saturating_duration_since(self.system.now());
                if stop.recv_timeout(wait) != Err(RecvTimeoutError::Timeout) {
                    self.stop();
                    return;
                }
                self.switch();
                if self.system.now() >= due {
                    break;
                }
            }
        }
    }

    /// One round. Problems are logged once, and the next round tries again.
    pub fn step(&mut self) {
        let problem = self.round().err().map(|error| format!("{error:#}"));
        if problem != self.problem {
            let message = problem.as_deref().unwrap_or("the gateway answers again");
            self.system.log(message);
            self.problem = problem;
        }
    }

    fn round(&mut self) -> Result<()> {
        let peers = match self.system.peers() {
            Ok(peers) => peers,
            Err(error) => {
                // A tunnel that stops loses its direct peers by itself. If
                // only the question failed, the next round removes them.
                self.paths.clear();
                self.system.tunnel_restarted();
                self.save()?;
                return Err(error.context("the tunnel is not active"));
            }
        };
        self.reconcile(&peers)?;
        self.listen(&peers)?;
        let local = self.system.local_endpoints();
        if let Ok(local) = &local {
            self.notice_move(local)?;
        }
        // Before the question, because that takes seconds when the way to the
        // gateway is bad. The others would take the silence for a broken path.
        self.send()?;
        let sent = self.system.now();
        let followed = match local.and_then(|local| self.ask(local)) {
            Ok(answer) => {
                if answer.interval.is_finite() {
                    let seconds = answer.interval.clamp(0.5, 30.0);
                    self.interval = Duration::from_secs_f64(seconds);
                }
                self.follow(&answer, &peers)
            }
            Err(error) => Err(error),
        };
        // An answer that could not be carried out counts as none. Otherwise a
        // device that left the group could keep its direct path.
        let now = self.system.now();
        if followed.is_ok() {
            self.last_answer = Some(now);
        } else {
            let lease = LEASE.max(4 * self.interval);
            if self.last_answer.is_none_or(|last| now - last > lease) {
                self.remove_all()?;
            }
        }
        if self.system.now() - sent > self.interval / 2 {
            self.send()?;
        }
        self.save()?;
        followed
    }

    /// Removes peers that an earlier run left behind, and notices when the
    /// tunnel was started again and lost the peers of this run.
    fn reconcile(&mut self, peers: &BTreeMap<String, Peer>) -> Result<()> {
        let before = self.paths.len();
        self.paths.retain(|key, _| peers.contains_key(key));
        if self.paths.len() != before {
            self.system.tunnel_restarted();
        }
        let paths = &self.paths;
        let left = self.state.added.iter();
        let left = left.filter(|key| !paths.contains_key(*key)).cloned();
        for key in left.collect::<Vec<_>>() {
            if peers.contains_key(&key) {
                self.system.set(&words(&["peer", &key, "remove"]))?;
            }
            self.state.added.remove(&key);
        }
        Ok(())
    }

    /// Notes which devices were heard lately. Each round of the other side
    /// sends at least one packet, so silence means that the path is broken.
    fn listen(&mut self, peers: &BTreeMap<String, Peer>) -> Result<()> {
        let now = self.system.now();
        let isolated = self.system.is_isolated();
        let mut silent = Vec::new();
        for (key, path) in &mut self.paths {
            let received = peers.get(key).map_or(0, |peer| peer.received);
            if received > path.received {
                path.last = Some(now);
            }
            path.received = received;
            let limit = self.interval.mul_f64(3.5);
            // A device that direct packets could pass through takes no part.
            path.heard = isolated && path.last.is_some_and(|last| now - last < limit);
            if !path.heard {
                path.switch = None;
                silent.push(key.clone());
            }
        }
        for key in silent {
            self.go(&key, false)?;
        }
        Ok(())
    }

    /// In another network, direct packets no longer arrive, in most cases in
    /// both directions. Waiting for the silence would take several intervals.
    fn notice_move(&mut self, local: &[SocketAddr]) -> Result<()> {
        // Only the first one, because those of virtual machines come and go.
        let here = |home: IpAddr| local.iter().any(|place| place.ip() == home);
        if self.home.is_some_and(here) {
            return Ok(());
        }
        let moved = self.home.is_some();
        self.home = local.first().map(SocketAddr::ip);
        if !moved {
            return Ok(());
        }
        let keys: Vec<_> = self.paths.keys().cloned().collect();
        for key in keys {
            self.go(&key, false)?;
            if let Some(path) = self.paths.get_mut(&key) {
                path.heard = false;
                path.tries = 0;
                path.tried = None;
            }
        }
        Ok(())
    }

    fn ask(&mut self, local: Vec<SocketAddr>) -> Result<Answer> {
        let heard = self.paths.iter().filter(|(_, path)| path.heard);
        let question = Question {
            version: VERSION,
            heard: heard.map(|(key, _)| key.clone()).collect(),
            local,
        };
        self.system.ask(&question)
    }

    /// The addresses to reach this device at, if it is safe to do so directly.
    fn acceptable(
        &self,
        device: &Device,
        fixed: &[(&String, &Peer)],
        gateway: &Peer,
        own: &[IpAddr],
    ) -> Option<Vec<IpAddr>> {
        // Peers from the tunnel's own configuration are never touched. That
        // includes the gateway.
        if !is_key(&device.key)
            || device.endpoints.is_empty()
            || fixed.iter().any(|(key, _)| **key == device.key)
        {
            return None;
        }
        let single: Option<Vec<IpAddr>> = device.addresses.iter().map(|net| net.single()).collect();
        let mut addresses = single?;
        if addresses
            .iter()
            .any(|a| own.contains(a) || *a == self.gateway)
        {
            return None;
        }
        // Falling back works only if the gateway's own networks include the
        // address, and not as an entry of its own: WireGuard would move it.
        addresses.retain(|address| {
            let on_gateway = |net: &crate::net::Net| net.contains(*address);
            let entry = |net: &crate::net::Net| net.single() == Some(*address);
            gateway.allowed.iter().any(on_gateway)
                && !fixed.iter().any(|(_, peer)| peer.allowed.iter().any(entry))
        });
        (!addresses.is_empty()).then_some(addresses)
    }

    /// Makes the tunnel match the answer of the gateway.
    fn follow(&mut self, answer: &Answer, peers: &BTreeMap<String, Peer>) -> Result<()> {
        let fixed: Vec<_> = peers
            .iter()
            .filter(|(key, _)| !self.state.added.contains(*key))
            .collect();
        let gateway = fixed.iter().map(|(_, peer)| *peer);
        let gateway = gateway
            .clone()
            .find(|peer| peer.allowed.iter().any(|net| net.contains(self.gateway)))
            .context("the tunnel has no peer for the gateway")?;
        let own = self.system.own_addresses()?;
        let mut taken = BTreeSet::new();
        let mut wanted = BTreeMap::new();
        for device in answer.devices.iter().take(MAX_DEVICES) {
            if let Some(addresses) = self.acceptable(device, &fixed, gateway, &own)
                && addresses.iter().all(|address| taken.insert(*address))
            {
                wanted.insert(device.key.clone(), (device, addresses));
            }
        }
        let gone: Vec<_> = self
            .paths
            .iter()
            .filter(|(key, path)| {
                let wanted = wanted.get(*key);
                wanted.is_none_or(|(_, addresses)| *addresses != path.addresses)
            })
            .map(|(key, _)| key.clone())
            .collect();
        for key in gone {
            self.remove(&key)?;
        }
        for (key, (device, addresses)) in wanted {
            self.update(&key, device, addresses)?;
        }
        Ok(())
    }

    fn update(&mut self, key: &str, device: &Device, addresses: Vec<IpAddr>) -> Result<()> {
        let now = self.system.now();
        let path = self.paths.entry(key.to_owned()).or_insert_with(|| Path {
            addresses,
            tries: 0,
            tried: None,
            received: 0,
            last: None,
            heard: false,
            direct: false,
            switch: None,
        });
        if !path.heard {
            path.switch = None;
            if path.tried.is_none_or(|tried| now - tried >= ATTEMPT) {
                let known = &device.endpoints[..device.endpoints.len().min(MAX_ENDPOINTS)];
                let endpoint = known[path.tries % known.len()].to_string();
                path.tries += 1;
                path.tried = Some(now);
                path.received = 0;
                path.last = None;
                // First, so that a killed program can clean up later.
                self.state.added.insert(key.to_owned());
                self.save()?;
                // Two commands, because one would keep the old session.
                self.system.set(&words(&["peer", key, "remove"]))?;
                // The keepalive sends the first packet at once.
                let keepalive = ["persistent-keepalive", "25"];
                self.system.set(&words(
                    &[&["peer", key, "endpoint", &endpoint][..], &keepalive].concat(),
                ))?;
            }
        } else if let Some(seconds) = device.direct_in {
            if !path.direct && seconds.is_finite() {
                path.switch = Some(now + Duration::from_secs_f64(seconds.clamp(0.0, 60.0)));
            }
        } else {
            path.switch = None;
            self.go(key, false)?;
        }
        Ok(())
    }

    /// Turning the keepalive on sends one packet at once.
    fn send(&mut self) -> Result<()> {
        let arguments: Vec<_> = self
            .paths
            .keys()
            .flat_map(|key| {
                let off = ["peer", key, "persistent-keepalive", "off"];
                let on = ["peer", key, "persistent-keepalive", "25"];
                words(&[off, on].concat())
            })
            .collect();
        if arguments.is_empty() {
            return Ok(());
        }
        self.system.set(&arguments)
    }

    /// Carries out the switches that are due.
    pub fn switch(&mut self) {
        let now = self.system.now();
        let mut due = Vec::new();
        for (key, path) in &mut self.paths {
            if path.switch.is_some_and(|switch| switch <= now) {
                path.switch = None;
                due.push(key.clone());
            }
        }
        for key in due {
            if let Err(error) = self.go(&key, true).and_then(|()| self.save()) {
                self.system.log(&format!("{error:#}"));
            }
        }
    }

    /// Gives the device's addresses to the direct peer, or back to the gateway.
    fn go(&mut self, key: &str, direct: bool) -> Result<()> {
        let Some(path) = self.paths.get_mut(key) else {
            return Ok(());
        };
        if path.direct == direct {
            return Ok(());
        }
        let addresses: Vec<_> = path.addresses.iter().map(ToString::to_string).collect();
        let allowed = if direct {
            addresses.join(",")
        } else {
            String::new()
        };
        self.system
            .set(&words(&["peer", key, "allowed-ips", &allowed]))?;
        path.direct = direct;
        let way = if direct {
            "directly"
        } else {
            "over the gateway"
        };
        self.system
            .log(&format!("{} is now reached {way}", addresses.join(" and ")));
        Ok(())
    }

    fn remove(&mut self, key: &str) -> Result<()> {
        self.go(key, false)?;
        self.system.set(&words(&["peer", key, "remove"]))?;
        self.paths.remove(key);
        self.state.added.remove(key);
        Ok(())
    }

    fn remove_all(&mut self) -> Result<()> {
        for key in self.state.added.clone() {
            self.remove(&key)?;
        }
        Ok(())
    }

    fn save(&mut self) -> Result<()> {
        let paths = self.paths.values();
        let direct = paths.flat_map(|path| path.addresses.iter().map(|a| (*a, path.direct)));
        let state = State {
            added: self.state.added.clone(),
            direct: direct.collect(),
        };
        self.system.save(&state)?;
        self.state = state;
        Ok(())
    }

    pub fn stop(&mut self) {
        // Hearing nobody makes the others use the gateway at their next
        // question. Otherwise they would first wait for this device.
        if self.paths.values().any(|path| path.direct) {
            for path in self.paths.values_mut() {
                path.heard = false;
            }
            let local = self.system.local_endpoints();
            let _ = local.and_then(|local| self.ask(local));
        }
        if self.system.peers().is_ok()
            && let Err(error) = self.remove_all()
        {
            self.system.log(&format!("{error:#}"));
        }
        self.paths.clear();
        if let Err(error) = self.save() {
            self.system.log(&format!("{error:#}"));
        }
    }
}
