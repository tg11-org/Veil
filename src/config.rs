//! The versioned Veil profile (`veil.toml`) and its validation.
//!
//! A profile says what protection the user wants. Components keep their own
//! configuration; Veil compares the two and never edits component files.

use std::path::{Path, PathBuf};

use anyhow::{Context, Result, bail, ensure};
use schemars::JsonSchema;
use serde::{Deserialize, Serialize};

pub const SCHEMA_VERSION: u32 = 1;

#[derive(Debug, Clone, Deserialize, Serialize, JsonSchema)]
#[serde(deny_unknown_fields)]
#[schemars(title = "Veil profile (veil.toml), schema version 1")]
pub struct Profile {
    /// Must be 1.
    pub schema_version: u32,
    pub veil: Veil,
    #[serde(default)]
    pub cloak: Cloak,
    /// The gateway to connect to. Required by the tunnel modes.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub relay: Option<Relay>,
    #[serde(default)]
    pub dns: Dns,
    #[serde(default)]
    pub umbra: Umbra,
    #[serde(default)]
    pub mist: Mist,
}

#[derive(Debug, Clone, Deserialize, Serialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub struct Veil {
    /// Profile name. Must match the file name without `.toml`.
    pub profile: String,
    pub mode: Mode,
    /// Veil has no telemetry, so only `false` is accepted.
    #[serde(default)]
    pub telemetry: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize, Serialize, JsonSchema)]
#[serde(rename_all = "kebab-case")]
pub enum Mode {
    /// All traffic and DNS go through Cloak and Relay.
    FullTunnel,
    /// Only DNS is protected, by Umbra.
    DnsOnly,
    /// Applications opt in through an authenticated local proxy.
    ProxyOnly,
    /// Selected networks or applications go through the tunnel.
    SplitTunnel,
    /// Only private networks and internal DNS zones are reached.
    PrivateNetwork,
}

impl Mode {
    pub fn uses_tunnel(self) -> bool {
        matches!(
            self,
            Self::FullTunnel | Self::SplitTunnel | Self::PrivateNetwork
        )
    }
}

#[derive(Debug, Clone, Deserialize, Serialize, JsonSchema)]
#[serde(deny_unknown_fields, default)]
pub struct Cloak {
    pub enabled: bool,
    /// Path of `cloak.toml`. Uses the Cloak default when unset.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub config: Option<PathBuf>,
    /// Block traffic outside the tunnel whenever the tunnel is not up.
    pub kill_switch: bool,
    /// Route IPv4 through the tunnel. When false, IPv4 is blocked, not leaked.
    pub ipv4: bool,
    /// Route IPv6 through the tunnel. When false, IPv6 is blocked, not leaked.
    pub ipv6: bool,
    pub split_tunnel: bool,
    pub restore_network_on_disconnect: bool,
}

impl Default for Cloak {
    fn default() -> Self {
        Self {
            enabled: false,
            config: None,
            kill_switch: true,
            ipv4: true,
            ipv6: true,
            split_tunnel: false,
            restore_network_on_disconnect: true,
        }
    }
}

#[derive(Debug, Clone, Deserialize, Serialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub struct Relay {
    /// Gateway address, as `host:port` or `[ipv6]:port`.
    pub endpoint: String,
    #[serde(default)]
    pub transport: Transport,
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Deserialize, Serialize, JsonSchema)]
#[serde(rename_all = "lowercase")]
pub enum Transport {
    #[default]
    Wireguard,
}

#[derive(Debug, Clone, Deserialize, Serialize, JsonSchema)]
#[serde(deny_unknown_fields, default)]
pub struct Dns {
    pub provider: DnsProvider,
    pub mode: DnsMode,
    /// Veil never falls back to the system or ISP resolver, so only `false`
    /// is accepted.
    pub fallback_to_system: bool,
    /// Redirect or block conventional DNS (port 53) that bypasses Umbra.
    pub intercept_standard_dns: bool,
}

impl Default for Dns {
    fn default() -> Self {
        Self {
            provider: DnsProvider::Umbra,
            mode: DnsMode::Local,
            fallback_to_system: false,
            intercept_standard_dns: false,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize, Serialize, JsonSchema)]
#[serde(rename_all = "lowercase")]
pub enum DnsProvider {
    Umbra,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize, Serialize, JsonSchema)]
#[serde(rename_all = "lowercase")]
pub enum DnsMode {
    /// Umbra runs on this device or on the local network.
    Local,
    /// DNS reaches Umbra through the tunnel.
    Tunnel,
}

/// What this profile expects of Umbra. `umbra.toml` is the only place that
/// configures Umbra; `veilctl doctor` reports any difference.
#[derive(Debug, Clone, Deserialize, Serialize, JsonSchema)]
#[serde(deny_unknown_fields, default)]
pub struct Umbra {
    /// Path of `umbra.toml`. Uses the Umbra default when unset.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub config: Option<PathBuf>,
    pub mode: UmbraMode,
    pub dnssec: bool,
    pub cache: bool,
    pub query_logging: bool,
    pub filtering: bool,
}

impl Default for Umbra {
    fn default() -> Self {
        Self {
            config: None,
            mode: UmbraMode::Recursive,
            dnssec: true,
            cache: true,
            query_logging: false,
            filtering: false,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize, Serialize, JsonSchema)]
#[serde(rename_all = "kebab-case")]
pub enum UmbraMode {
    Recursive,
    EncryptedUpstream,
}

#[derive(Debug, Clone, Default, Deserialize, Serialize, JsonSchema)]
#[serde(deny_unknown_fields, default)]
pub struct Mist {
    /// Mist is not implemented, so only `false` is accepted.
    pub enabled: bool,
}

/// Profile names become file names, so only a safe alphabet is accepted.
pub fn check_name(name: &str) -> Result<()> {
    ensure!(
        (1..=64).contains(&name.len())
            && name
                .bytes()
                .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-' || b == b'_'),
        "profile name {name:?} must be 1 to 64 characters from a-z, 0-9, '-' and '_'"
    );
    Ok(())
}

impl Profile {
    /// A DNS-only profile, which needs no gateway.
    pub fn dns_only(name: &str) -> Self {
        Self {
            schema_version: SCHEMA_VERSION,
            veil: Veil {
                profile: name.into(),
                mode: Mode::DnsOnly,
                telemetry: false,
            },
            cloak: Cloak::default(),
            relay: None,
            dns: Dns::default(),
            umbra: Umbra::default(),
            mist: Mist::default(),
        }
    }

    pub fn load(path: &Path) -> Result<Self> {
        let text = std::fs::read_to_string(path)
            .with_context(|| format!("cannot read {}", path.display()))?;
        Self::parse(&text).with_context(|| format!("invalid profile {}", path.display()))
    }

    pub fn parse(text: &str) -> Result<Self> {
        #[derive(Deserialize)]
        struct Version {
            schema_version: Option<u32>,
        }
        let version: Version = toml::from_str(text)?;
        match version.schema_version {
            Some(SCHEMA_VERSION) => {}
            Some(other) => bail!(
                "schema_version {other} is not supported; this build supports {SCHEMA_VERSION}"
            ),
            None => bail!("schema_version is missing; set it to {SCHEMA_VERSION}"),
        }
        let profile: Self = toml::from_str(text)?;
        profile.validate()?;
        Ok(profile)
    }

    pub fn to_toml(&self) -> Result<String> {
        Ok(toml::to_string(self)?)
    }

    fn validate(&self) -> Result<()> {
        check_name(&self.veil.profile)?;
        ensure!(
            !self.veil.telemetry,
            "veil.telemetry must be false; Veil has no telemetry"
        );
        ensure!(
            !self.dns.fallback_to_system,
            "dns.fallback_to_system must be false; falling back would send queries to the ISP"
        );
        ensure!(
            !self.mist.enabled,
            "mist.enabled must be false; Mist is not implemented"
        );

        let mode = self.veil.mode;
        if let Some(relay) = &self.relay {
            check_endpoint(&relay.endpoint).context("relay.endpoint")?;
        }
        if mode.uses_tunnel() {
            ensure!(self.relay.is_some(), "this mode needs a [relay] section");
            ensure!(self.cloak.enabled, "this mode needs cloak.enabled = true");
            ensure!(
                self.cloak.ipv4 || self.cloak.ipv6,
                "cloak.ipv4 and cloak.ipv6 are both false, so nothing could connect"
            );
        } else {
            ensure!(
                self.dns.mode != DnsMode::Tunnel,
                "dns.mode = \"tunnel\" needs a mode that uses a tunnel"
            );
        }
        if mode == Mode::FullTunnel {
            ensure!(
                self.dns.mode == DnsMode::Tunnel,
                "full-tunnel needs dns.mode = \"tunnel\"; otherwise DNS leaves outside the tunnel"
            );
        }
        if mode == Mode::DnsOnly {
            ensure!(
                !self.cloak.enabled,
                "dns-only does not use Cloak; set cloak.enabled = false"
            );
        }
        ensure!(
            self.cloak.split_tunnel == (mode == Mode::SplitTunnel),
            "cloak.split_tunnel must be true in split-tunnel mode and false in every other mode"
        );
        Ok(())
    }
}

fn check_endpoint(endpoint: &str) -> Result<()> {
    if endpoint
        .parse::<std::net::SocketAddr>()
        .is_ok_and(|a| a.port() != 0)
    {
        return Ok(());
    }
    let (host, port) = endpoint.rsplit_once(':').context("expected host:port")?;
    let valid_host = !host.is_empty()
        && host.len() <= 253
        && host.split('.').all(|label| {
            !label.is_empty()
                && label
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b == b'-')
        });
    ensure!(valid_host, "invalid host {host:?}");
    ensure!(
        port.parse::<u16>().is_ok_and(|p| p != 0),
        "invalid port {port:?}"
    );
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    const FULL_TUNNEL: &str = include_str!("../examples/full-tunnel.toml");

    fn error(text: &str) -> String {
        format!("{:#}", Profile::parse(text).unwrap_err())
    }

    #[test]
    fn examples_are_valid() {
        Profile::parse(FULL_TUNNEL).unwrap();
        Profile::parse(include_str!("../examples/dns-only.toml")).unwrap();
    }

    #[test]
    fn generated_profile_round_trips() {
        let text = Profile::dns_only("home").to_toml().unwrap();
        assert_eq!(Profile::parse(&text).unwrap().veil.profile, "home");
    }

    #[test]
    fn rejects_settings_that_would_weaken_privacy() {
        let change = |from: &str, to: &str| {
            assert!(FULL_TUNNEL.contains(from), "{from}");
            error(&FULL_TUNNEL.replace(from, to))
        };
        assert!(change("telemetry = false", "telemetry = true").contains("telemetry"));
        assert!(change("fallback_to_system = false", "fallback_to_system = true").contains("ISP"));
        assert!(change("mode = \"tunnel\"", "mode = \"local\"").contains("outside the tunnel"));
        assert!(change("split_tunnel = false", "split_tunnel = true").contains("split_tunnel"));
    }

    #[test]
    fn rejects_unknown_keys_and_unavailable_features() {
        assert!(error(&format!("{FULL_TUNNEL}\n[cloak2]\n")).contains("cloak2"));
        let mist = FULL_TUNNEL.replace("[mist]\nenabled = false", "[mist]\nenabled = true");
        assert!(error(&mist).contains("not implemented"));
        assert!(error("schema_version = 9").contains("not supported"));
    }

    #[test]
    fn checks_endpoints() {
        for good in [
            "203.0.113.10:51820",
            "[2001:db8::1]:51820",
            "relay.example:51820",
        ] {
            check_endpoint(good).unwrap();
        }
        for bad in [
            "relay.example",
            "relay.example:0",
            ":51820",
            "a b:1",
            "2001:db8::1:x",
        ] {
            assert!(check_endpoint(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn names_cannot_escape_the_profile_directory() {
        for bad in ["", "../x", "a/b", "a\\b", "A", "a.b"] {
            assert!(check_name(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn published_schema_is_current() {
        let generated = serde_json::to_string_pretty(&schemars::schema_for!(Profile)).unwrap();
        let path = concat!(env!("CARGO_MANIFEST_DIR"), "/schemas/veil.v1.schema.json");
        if std::env::var_os("UPDATE_SCHEMA").is_some() {
            std::fs::write(path, generated + "\n").unwrap();
            return;
        }
        let published = std::fs::read_to_string(path).unwrap().replace('\r', "");
        assert!(
            published.trim_end() == generated,
            "the published schema is stale; run: UPDATE_SCHEMA=1 cargo test"
        );
    }
}
