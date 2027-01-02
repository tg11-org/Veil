//! Two agents on simulated tunnels, with a simulated gateway and clock.

use std::cell::RefCell;
use std::collections::{BTreeMap, BTreeSet};
use std::net::{IpAddr, SocketAddr};
use std::rc::Rc;
use std::time::{Duration, Instant};

use anyhow::{Result, anyhow, bail};
use veil_direct::agent::{Agent, State, System};
use veil_direct::net::Net;
use veil_direct::protocol::{Answer, Device, Question};
use veil_direct::wg::Peer;

const GATEWAY: &str = "GGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGGG=";
const KEYS: [&str; 2] = [
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
    "BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB=",
];

fn ip(text: &str) -> IpAddr {
    text.parse().unwrap()
}

fn net(text: &str) -> Net {
    text.parse().unwrap()
}

#[derive(Default)]
struct Tunnel {
    up: bool,
    isolated: bool,
    /// Windows does not say which addresses the tunnel has.
    addresses_unknown: bool,
    peers: BTreeMap<String, Peer>,
    saved: State,
    heard: BTreeSet<String>,
    local: Vec<SocketAddr>,
    /// Whether a packet went to the other device since the last question.
    sent: bool,
    silent_questions: usize,
    log: Vec<String>,
}

struct World {
    now: Instant,
    tunnels: [Tunnel; 2],
    /// Whether packets from the first to the second arrive, and the reverse.
    open: [bool; 2],
    gateway_answers: bool,
    same_group: bool,
    switch: Option<Instant>,
    addresses: [Vec<Net>; 2],
}

struct Simulated {
    number: usize,
    world: Rc<RefCell<World>>,
}

impl Simulated {
    fn other(&self) -> usize {
        1 - self.number
    }
}

impl System for Simulated {
    fn now(&self) -> Instant {
        self.world.borrow().now
    }

    fn peers(&mut self) -> Result<BTreeMap<String, Peer>> {
        let world = self.world.borrow();
        let tunnel = &world.tunnels[self.number];
        if !tunnel.up {
            bail!("no such tunnel");
        }
        Ok(tunnel.peers.clone())
    }

    fn set(&mut self, arguments: &[String]) -> Result<()> {
        let mut world = self.world.borrow_mut();
        assert!(world.tunnels[self.number].up);
        let mut key = String::new();
        let mut words = arguments.iter();
        while let Some(word) = words.next() {
            if word == "peer" {
                key = words.next().unwrap().clone();
                assert_ne!(key, GATEWAY, "the gateway must never change");
                continue;
            }
            let own = &mut world.tunnels[self.number].peers;
            match word.as_str() {
                "remove" => drop(own.remove(&key)),
                "endpoint" => {
                    words.next().unwrap();
                    own.entry(key.clone()).or_default();
                }
                "allowed-ips" => {
                    let nets = words.next().unwrap().split(',').filter(|n| !n.is_empty());
                    let nets = nets
                        .map(|n| net(&format!("{n}/{}", if n.contains(':') { 128 } else { 32 })));
                    own.get_mut(&key).unwrap().allowed = nets.collect();
                }
                "persistent-keepalive" => {
                    let on = words.next().unwrap() == "25";
                    if on {
                        world.tunnels[self.number].sent = true;
                    }
                    let (own_key, open) = (KEYS[self.number], world.open[self.number]);
                    let other = &mut world.tunnels[self.other()];
                    // WireGuard ignores senders that it does not know.
                    if let Some(peer) = other.peers.get_mut(own_key)
                        && on
                        && open
                    {
                        peer.received += 32;
                    }
                }
                _ => panic!("{word}"),
            }
        }
        Ok(())
    }

    fn own_addresses(&mut self) -> Result<Vec<IpAddr>> {
        let world = self.world.borrow();
        if world.tunnels[self.number].addresses_unknown {
            bail!("cannot read the network addresses");
        }
        Ok(world.addresses[self.number]
            .iter()
            .filter_map(Net::single)
            .collect())
    }

    fn local_endpoints(&mut self) -> Result<Vec<SocketAddr>> {
        Ok(self.world.borrow().tunnels[self.number].local.clone())
    }

    fn is_isolated(&mut self) -> bool {
        self.world.borrow().tunnels[self.number].isolated
    }

    fn tunnel_restarted(&mut self) {}

    fn ask(&mut self, question: &Question) -> Result<Answer> {
        let mut guard = self.world.borrow_mut();
        let world = &mut *guard;
        let tunnel = &mut world.tunnels[self.number];
        if !std::mem::take(&mut tunnel.sent) {
            tunnel.silent_questions += 1;
        }
        if !world.gateway_answers {
            return Err(anyhow!("no answer"));
        }
        world.tunnels[self.number].heard = question.heard.iter().cloned().collect();
        let both = (0..2).all(|n| world.tunnels[n].heard.contains(KEYS[1 - n]));
        let later = world.now + Duration::from_secs(4);
        world.switch = both.then(|| world.switch.unwrap_or(later));
        let device = Device {
            key: KEYS[self.other()].into(),
            addresses: world.addresses[self.other()].clone(),
            endpoints: vec!["192.0.2.1:5".parse()?, "192.0.2.2:5".parse()?],
            direct_in: world
                .switch
                .map(|s| s.saturating_duration_since(world.now).as_secs_f64()),
        };
        Ok(Answer {
            version: 1,
            interval: 2.0,
            devices: if world.same_group {
                vec![device]
            } else {
                Vec::new()
            },
        })
    }

    fn save(&mut self, state: &State) -> Result<()> {
        self.world.borrow_mut().tunnels[self.number].saved = state.clone();
        Ok(())
    }

    fn log(&mut self, message: &str) {
        self.world.borrow_mut().tunnels[self.number]
            .log
            .push(message.into());
    }
}

struct Test {
    world: Rc<RefCell<World>>,
    agents: Vec<Option<Agent<Simulated>>>,
}

impl Test {
    fn new() -> Self {
        let tunnel = || Tunnel {
            up: true,
            isolated: true,
            peers: gateway_only("0.0.0.0/0"),
            ..Tunnel::default()
        };
        let world = Rc::new(RefCell::new(World {
            now: Instant::now(),
            tunnels: [tunnel(), tunnel()],
            open: [true, true],
            gateway_answers: true,
            same_group: true,
            switch: None,
            addresses: [vec![net("10.77.0.2/32")], vec![net("10.77.0.3/32")]],
        }));
        let mut test = Self {
            world,
            agents: vec![None, None],
        };
        test.start(0);
        test.start(1);
        test
    }

    fn start(&mut self, number: usize) {
        let state = self.world.borrow().tunnels[number].saved.clone();
        let system = Simulated {
            number,
            world: Rc::clone(&self.world),
        };
        self.agents[number] = Some(Agent::new(system, ip("10.77.0.1"), state));
    }

    /// Lets time pass, and returns for how many seconds the two devices could
    /// not reach each other because only one of them had switched.
    fn wait(&mut self, seconds: u32) -> f64 {
        let mut split = 0.0;
        for tick in 0..seconds * 10 {
            self.world.borrow_mut().now += Duration::from_millis(100);
            for (number, agent) in self.agents.iter_mut().enumerate() {
                let Some(agent) = agent else { continue };
                // The second one runs half a second later.
                if tick % 20 == u32::try_from(number).unwrap() * 5 {
                    agent.step();
                }
                agent.switch();
            }
            if self.direct(0) != self.direct(1) {
                split += 0.1;
            }
        }
        split
    }

    fn direct(&self, number: usize) -> bool {
        let world = self.world.borrow();
        let peer = world.tunnels[number].peers.get(KEYS[1 - number]);
        peer.is_some_and(|peer| !peer.allowed.is_empty())
    }

    fn both(&self) -> bool {
        self.direct(0) && self.direct(1)
    }

    fn neither(&self) -> bool {
        !self.direct(0) && !self.direct(1)
    }

    fn change(&self, change: impl FnOnce(&mut World)) {
        change(&mut self.world.borrow_mut());
    }

    fn only_gateway(&self, number: usize) -> bool {
        self.world.borrow().tunnels[number]
            .peers
            .keys()
            .eq([GATEWAY])
    }
}

fn gateway_only(allowed: &str) -> BTreeMap<String, Peer> {
    let peer = Peer {
        allowed: vec![net(allowed)],
        received: 0,
    };
    [(GATEWAY.to_owned(), peer)].into()
}

#[test]
fn both_switch_together_and_clean_up() {
    let mut test = Test::new();
    assert_eq!(test.wait(4), 0.0);
    assert!(test.neither(), "they agree on a moment first");
    assert!(test.wait(16) < 0.2);
    assert!(test.both());
    let mut agent = test.agents[0].take().unwrap();
    agent.stop();
    assert!(test.only_gateway(0));
    assert_eq!(test.world.borrow().tunnels[0].saved, State::default());
    test.wait(2);
    assert!(!test.direct(1), "the other one is told");
}

#[test]
fn broken_paths_go_back_to_the_gateway_and_recover() {
    for open in [[false, false], [true, false], [false, true]] {
        let mut test = Test::new();
        test.wait(20);
        assert!(test.both());
        test.change(|world| world.open = open);
        test.wait(12);
        assert!(test.neither(), "{open:?}");
        test.change(|world| world.open = [true, true]);
        test.wait(25);
        assert!(test.both(), "{open:?}");
    }
}

#[test]
fn other_devices_do_not_wait_for_a_slow_gateway() {
    let mut test = Test::new();
    test.wait(20);
    test.change(|world| world.tunnels[0].silent_questions = 0);
    test.wait(20);
    assert_eq!(
        test.world.borrow().tunnels[0].silent_questions,
        0,
        "a question can take seconds, so the packets have to come first"
    );
}

#[test]
fn a_device_in_another_network_uses_the_gateway_at_once() {
    let mut test = Test::new();
    let place = |text: &str| -> SocketAddr { text.parse().unwrap() };
    let (home, virtual_one) = (place("192.168.1.5:7"), place("172.20.0.1:7"));
    test.change(|world| world.tunnels[0].local = vec![home, virtual_one]);
    test.wait(20);
    test.change(|world| world.tunnels[0].local = vec![home]);
    test.wait(4);
    assert!(test.both(), "a virtual machine that stops is no move");
    test.change(|world| world.tunnels[0].local = vec![place("10.9.9.9:7")]);
    test.wait(3);
    assert!(test.neither());
    test.wait(20);
    assert!(test.both());
}

#[test]
fn ends_without_the_group_or_the_gateway() {
    let mut test = Test::new();
    test.wait(20);
    test.change(|world| world.same_group = false);
    test.wait(3);
    assert!(test.only_gateway(0) && test.only_gateway(1));

    let mut test = Test::new();
    test.wait(20);
    test.change(|world| world.gateway_answers = false);
    test.wait(6);
    assert!(test.both(), "one missing answer is no reason");
    test.wait(10);
    assert!(test.only_gateway(0) && test.only_gateway(1));
    assert_eq!(
        test.world.borrow().tunnels[0].log.len(),
        3,
        "each problem is logged once"
    );
}

#[test]
fn ends_when_answers_cannot_be_followed() {
    let mut test = Test::new();
    test.wait(20);
    assert!(test.both());
    test.change(|world| {
        world.tunnels[0].addresses_unknown = true;
        world.same_group = false;
    });
    test.wait(16);
    assert!(
        test.only_gateway(0),
        "a removed device kept its direct path"
    );
}

#[test]
fn a_killed_agent_is_cleaned_up_at_the_next_start() {
    let mut test = Test::new();
    test.wait(20);
    test.agents[0] = None;
    test.change(|world| world.same_group = false);
    test.wait(4);
    assert!(test.direct(0), "nobody removed it");
    test.change(|world| world.gateway_answers = false);
    test.start(0);
    test.wait(2);
    assert!(test.only_gateway(0));
}

#[test]
fn survives_a_restart_of_the_tunnel() {
    let mut test = Test::new();
    test.wait(20);
    test.change(|world| world.tunnels[0].up = false);
    test.wait(10);
    test.change(|world| {
        world.tunnels[0].up = true;
        world.tunnels[0].peers = gateway_only("0.0.0.0/0");
    });
    test.wait(30);
    assert!(test.both());
    // So quickly that the agent never saw the tunnel down.
    test.change(|world| world.tunnels[0].peers = gateway_only("0.0.0.0/0"));
    test.wait(30);
    assert!(test.both());
}

#[test]
fn a_device_that_forwards_packets_stays_on_the_gateway() {
    let mut test = Test::new();
    test.change(|world| world.tunnels[0].isolated = false);
    test.wait(30);
    assert!(test.neither());
    test.change(|world| world.tunnels[0].isolated = true);
    test.wait(30);
    assert!(test.both());
    test.change(|world| world.tunnels[0].isolated = false);
    test.wait(4);
    assert!(test.neither());
}

#[test]
fn refuses_what_it_could_not_undo() {
    // The tunnel's own configuration already has this device or its address.
    for (key, allowed) in [(KEYS[1], "10.77.9.0/24"), (GATEWAY, "10.77.0.3/32")] {
        let mut test = Test::new();
        test.change(|world| {
            let peers = &mut world.tunnels[0].peers;
            peers
                .entry(key.into())
                .or_default()
                .allowed
                .push(net(allowed));
        });
        let before = test.world.borrow().tunnels[0].peers[key].allowed.clone();
        test.wait(20);
        assert_eq!(test.world.borrow().tunnels[0].peers[key].allowed, before);
        assert!(!test.direct(1), "{key}");
    }
    // Addresses that this device, the gateway or nobody in the tunnel has.
    for address in [
        "10.77.0.2/32",
        "10.77.0.1/32",
        "10.77.0.0/24",
        "192.0.2.1/32",
    ] {
        let mut test = Test::new();
        test.change(|world| {
            world.tunnels[0].peers = gateway_only("10.77.0.0/24");
            world.addresses[1] = vec![net(address)];
        });
        test.wait(20);
        assert!(test.only_gateway(0), "{address}");
    }
}
