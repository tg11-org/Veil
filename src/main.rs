//! `veilctl`: the management command for the Veil suite.

mod component;
mod config;
mod store;

use std::io::Write;
use std::path::PathBuf;
use std::process::ExitCode;

use anyhow::{Context, Result, ensure};
use clap::{Parser, Subcommand};
use serde::Serialize;
use serde_json::{Value, json};

use crate::component::{CONTRACT_VERSION, Component, Reply};
use crate::config::{DnsMode, Mode, Profile};
use crate::store::Store;

/// Exit status for features that do not exist yet (EX_UNAVAILABLE).
const EXIT_UNAVAILABLE: u8 = 69;

#[derive(Parser)]
#[command(
    name = "veilctl",
    version,
    about = "Veil, a network privacy suite. Privacy by architecture.",
    after_help = "Commands marked [unavailable] are planned. They always fail with exit status 69."
)]
struct Cli {
    /// Directory that holds the profiles
    #[arg(long, global = true, env = "VEIL_CONFIG_DIR")]
    config_dir: Option<PathBuf>,
    /// Print one JSON object instead of text
    #[arg(long, global = true)]
    json: bool,
    #[command(subcommand)]
    command: Command,
}

#[derive(Subcommand)]
enum Command {
    /// Create and select a first, DNS-only profile
    Init,
    /// Show the active profile and the installed components
    Status,
    /// Check the active profile against the installed components
    Doctor,
    /// Connect as the active profile says, after comparing it with Cloak
    Connect,
    /// Disconnect and restore the original network settings
    Disconnect {
        /// Restore them even if Cloak's configuration says to stay blocked
        #[arg(long)]
        restore: bool,
    },
    /// Apply a changed Cloak configuration, while traffic stays blocked
    Reconnect,
    /// Manage profiles
    #[command(subcommand)]
    Profile(ProfileCommand),
    /// Use and inspect the Umbra DNS service
    #[command(subcommand)]
    Dns(DnsCommand),
    /// Show gateways
    #[command(subcommand)]
    Relay(RelayCommand),
    /// Validate, export and import profiles
    #[command(subcommand)]
    Config(ConfigCommand),
    /// [unavailable] Manage system services (Phase 3)
    #[command(subcommand)]
    Service(ServiceCommand),
    /// Show versions of veilctl and the installed components
    Version,
}

#[derive(Subcommand)]
enum ProfileCommand {
    /// List profiles
    List,
    /// Create a DNS-only profile to edit
    Create { name: String },
    /// Make a profile the active one
    ///
    /// This does not change any network setting.
    Select { name: String },
}

#[derive(Subcommand)]
enum DnsCommand {
    /// Show whether Umbra is running, and its settings
    Status,
    /// Resolve a name through Umbra
    Resolve {
        name: String,
        #[arg(default_value = "A")]
        record_type: String,
    },
    /// Check UDP, TCP and DNSSEC behavior
    ///
    /// Resolves example.com and dnssec-failed.org unless other names are given.
    Test {
        #[arg(long)]
        signed_name: Option<String>,
        #[arg(long)]
        bogus_name: Option<String>,
    },
    /// Clear the whole DNS cache, or one name and its subdomains
    Flush { name: Option<String> },
    /// Verify with packet capture that DNS and other traffic stay in the tunnel
    LeakTest,
}

#[derive(Subcommand)]
enum RelayCommand {
    /// List the gateways of all profiles
    List,
    /// Show the state of the gateway that runs on this machine
    Status,
    /// [unavailable] Test a gateway (Phase 3)
    Test,
}

#[derive(Subcommand)]
enum ConfigCommand {
    /// Validate the active profile, or a file
    Validate { file: Option<PathBuf> },
    /// Print the active profile, or write it to a new file
    Export {
        #[arg(long, short)]
        output: Option<PathBuf>,
    },
    /// Add a profile from a file, without selecting it
    Import { file: PathBuf },
}

#[derive(Subcommand)]
enum ServiceCommand {
    /// [unavailable] Start the services (Phase 3)
    Start,
    /// [unavailable] Stop the services (Phase 3)
    Stop,
    /// [unavailable] Restart the services (Phase 3)
    Restart,
}

struct Report {
    exit: u8,
    text: String,
    data: Value,
}

impl Report {
    fn new(ok: bool, text: impl Into<String>, data: impl Serialize) -> Result<Self> {
        Ok(Self {
            exit: u8::from(!ok),
            text: text.into(),
            data: serde_json::to_value(data)?,
        })
    }

    fn unavailable(feature: &str, phase: u8) -> Self {
        let message = format!("{feature} is not implemented yet; it is planned for phase {phase}");
        Self {
            exit: EXIT_UNAVAILABLE,
            data: json!({ "error": message, "unavailable": true }),
            text: String::new(),
        }
    }
}

fn main() -> ExitCode {
    let cli = Cli::parse();
    let report = execute(&cli).unwrap_or_else(|error| Report {
        exit: 1,
        text: String::new(),
        data: json!({ "error": format!("{error:#}") }),
    });
    if cli.json {
        let envelope = Reply {
            contract_version: CONTRACT_VERSION,
            component: "veil".into(),
            ok: report.exit == 0,
            data: report.data,
        };
        println!("{}", json!(envelope));
    } else {
        if !report.text.is_empty() {
            println!("{}", report.text.trim_end());
        }
        if let Some(error) = report.data["error"].as_str() {
            eprintln!("veilctl: {error}");
        }
    }
    ExitCode::from(report.exit)
}

fn execute(cli: &Cli) -> Result<Report> {
    // Unavailable features fail before anything else can, so that the reason
    // shown is always the true one.
    match &cli.command {
        Command::Relay(RelayCommand::Test) => {
            return Ok(Report::unavailable("the gateway test", 3));
        }
        Command::Service(_) => return Ok(Report::unavailable("service management", 3)),
        _ => {}
    }

    let store = Store::new(cli.config_dir.clone())?;
    match &cli.command {
        Command::Init => init(&store),
        Command::Status => status(&store),
        Command::Doctor => doctor(&store),
        Command::Version => version(),
        Command::Profile(ProfileCommand::List) => {
            let active = store.active_name()?;
            let names = store.names()?;
            let mut text = String::new();
            for name in &names {
                let mark = if Some(name) == active.as_ref() {
                    "*"
                } else {
                    " "
                };
                text.push_str(&format!("{mark} {name}\n"));
            }
            if names.is_empty() {
                text = "no profiles; run: veilctl init".into();
            }
            Report::new(true, text, json!({ "profiles": names, "active": active }))
        }
        Command::Profile(ProfileCommand::Create { name }) => {
            config::check_name(name)?;
            let path = store.create(&Profile::dns_only(name))?;
            let data = json!({ "profile": name, "path": path });
            Report::new(true, format!("created {}", path.display()), data)
        }
        Command::Profile(ProfileCommand::Select { name }) => {
            store.select(name)?;
            let text = format!("{name} is now the active profile; no network setting was changed");
            Report::new(true, text, json!({ "active": name }))
        }
        Command::Config(command) => run_config(&store, command),
        Command::Dns(DnsCommand::LeakTest) => relayed(cloak(&store, &["leak-test"])?),
        Command::Dns(command) => dns(&store, command),
        Command::Connect => connect(&store, "up"),
        Command::Reconnect => connect(&store, "reconnect"),
        // Does not read the profile, so that a damaged one cannot keep anyone
        // from disconnecting.
        Command::Disconnect { restore } => {
            let args: &[&str] = if *restore {
                &["down", "--restore"]
            } else {
                &["down"]
            };
            let reply = component::call(Component::Cloak, args)?;
            relayed(reply.context("veil-cloak is not installed or not in PATH")?)
        }
        Command::Relay(RelayCommand::List) => relay_list(&store),
        Command::Relay(RelayCommand::Status) => relayed(
            component::call(Component::Relay, &["status"])?
                .context("veilrelay is not installed here; on a client, use \"veilctl status\"")?,
        ),
        Command::Relay(RelayCommand::Test) | Command::Service(_) => {
            unreachable!("handled above")
        }
    }
}

/// Runs `veil-cloak up` or `reconnect`, but only when Cloak's configuration
/// gives the protection that the profile promises.
fn connect(store: &Store, command: &str) -> Result<Report> {
    let profile = store.active()?;
    match profile.veil.mode {
        Mode::FullTunnel => {}
        Mode::DnsOnly => anyhow::bail!("profile {} has no tunnel", profile.veil.profile),
        _ => return Ok(Report::unavailable("this profile's mode", 4)),
    }
    let check = cloak(store, &["check"])?;
    ensure!(
        check.ok,
        "{}",
        check.data["error"]
            .as_str()
            .unwrap_or("veil-cloak check failed")
    );
    compare_cloak(&profile, &check.data["settings"])
        .context("Cloak does not match the profile, so nothing was changed")?;
    relayed(cloak(store, &[command])?)
}

fn relay_list(store: &Store) -> Result<Report> {
    let active = store.active_name()?;
    let mut text = String::new();
    let mut gateways = Vec::new();
    for name in store.names()? {
        let Some(relay) = store.load(&name)?.relay else {
            continue;
        };
        let is_active = Some(&name) == active.as_ref();
        let mark = if is_active { "*" } else { " " };
        text.push_str(&format!("{mark} {name}: {}\n", relay.endpoint));
        gateways.push(json!({ "profile": name, "endpoint": relay.endpoint, "active": is_active }));
    }
    if gateways.is_empty() {
        text = "no profile has a gateway".into();
    }
    Report::new(true, text, json!({ "gateways": gateways }))
}

fn init(store: &Store) -> Result<Report> {
    if let Some(name) = store.active_name()? {
        anyhow::bail!(
            "already initialized in {} with active profile {name:?}",
            store.dir().display()
        );
    }
    let path = store.create(&Profile::dns_only("default"))?;
    store.select("default")?;
    let text = format!(
        "created {}\nThis profile protects DNS only. Set up Umbra, then run: veilctl doctor",
        path.display()
    );
    Report::new(true, text, json!({ "active": "default", "path": path }))
}

fn run_config(store: &Store, command: &ConfigCommand) -> Result<Report> {
    match command {
        ConfigCommand::Validate { file } => {
            let profile = match file {
                Some(file) => Profile::load(file)?,
                None => store.active()?,
            };
            let name = &profile.veil.profile;
            let data = json!({ "valid": true, "profile": name });
            Report::new(true, format!("profile {name} is valid"), data)
        }
        ConfigCommand::Export { output } => {
            let profile = store.active()?;
            let text = profile.to_toml()?;
            let Some(path) = output else {
                return Report::new(true, text, json!({ "config": profile }));
            };
            std::fs::OpenOptions::new()
                .write(true)
                .create_new(true)
                .open(path)
                .and_then(|mut file| file.write_all(text.as_bytes()))
                .with_context(|| format!("cannot write {}", path.display()))?;
            let data = json!({ "path": path });
            Report::new(true, format!("wrote {}", path.display()), data)
        }
        ConfigCommand::Import { file } => {
            let profile = Profile::load(file)?;
            let path = store.create(&profile)?;
            let name = &profile.veil.profile;
            let text = format!("imported {name}; to use it, run: veilctl profile select {name}");
            Report::new(true, text, json!({ "profile": name, "path": path }))
        }
    }
}

/// Calls a component with the configuration path from the active profile.
/// Works without a profile, because components can be used on their own.
fn call(
    store: &Store,
    component: Component,
    path: impl Fn(Profile) -> Option<PathBuf>,
    args: &[&str],
) -> Result<Reply> {
    let config = match store.active_name()? {
        Some(name) => path(store.load(&name)?),
        None => None,
    };
    let mut full = Vec::new();
    if let Some(path) = &config {
        full.extend([
            "--config",
            path.to_str().context("a path is not valid UTF-8")?,
        ]);
    }
    full.extend(args);
    component::call(component, &full)?
        .with_context(|| format!("{} is not installed or not in PATH", component.program()))
}

fn umbra(store: &Store, args: &[&str]) -> Result<Reply> {
    call(
        store,
        Component::Umbra,
        |profile| profile.umbra.config,
        args,
    )
}

fn cloak(store: &Store, args: &[&str]) -> Result<Reply> {
    call(
        store,
        Component::Cloak,
        |profile| profile.cloak.config,
        args,
    )
}

/// Reports a component's reply as the result of this command.
fn relayed(reply: Reply) -> Result<Report> {
    let text = if reply.data.get("error").is_some() {
        String::new()
    } else {
        describe(&reply.data, 0)
    };
    let mut report = Report::new(reply.ok, text, reply.data)?;
    if report.data["unavailable"] == true {
        report.exit = EXIT_UNAVAILABLE;
    }
    Ok(report)
}

fn dns(store: &Store, command: &DnsCommand) -> Result<Report> {
    let args = match command {
        DnsCommand::Status => vec!["status"],
        DnsCommand::Resolve { name, record_type } => vec!["query", "--", name, record_type],
        DnsCommand::Test {
            signed_name,
            bogus_name,
        } => {
            let mut args = vec!["test"];
            if let Some(name) = signed_name {
                args.extend(["--signed-name", name]);
            }
            if let Some(name) = bogus_name {
                args.extend(["--bogus-name", name]);
            }
            args
        }
        DnsCommand::Flush { name: Some(name) } => vec!["cache", "flush", "--", name],
        DnsCommand::Flush { name: None } => vec!["cache", "flush", "--all"],
        DnsCommand::LeakTest => unreachable!("handled in execute"),
    };
    relayed(umbra(store, &args)?)
}

/// Indented `key: value` lines for data defined by another component.
fn describe(value: &Value, depth: usize) -> String {
    let indent = "  ".repeat(depth);
    match value {
        Value::Object(map) => map
            .iter()
            .filter(|(_, value)| !value.is_null())
            .map(|(key, value)| match value {
                Value::Object(_) | Value::Array(_) => {
                    format!("{indent}{key}:\n{}", describe(value, depth + 1))
                }
                _ => format!("{indent}{key}: {}", describe(value, 0)),
            })
            .collect(),
        Value::Array(items) if items.is_empty() => format!("{indent}none\n"),
        Value::Array(items) => items
            .iter()
            .map(|item| match item {
                Value::Object(map) => {
                    let fields: Vec<_> = map
                        .iter()
                        .map(|(key, value)| format!("{key}={}", describe(value, 0).trim_end()))
                        .collect();
                    format!("{indent}- {}\n", fields.join(" "))
                }
                _ => format!("{indent}- {}", describe(item, 0)),
            })
            .collect(),
        Value::String(text) => format!("{indent}{text}\n"),
        other => format!("{indent}{other}\n"),
    }
}

/// One line per component: its version, or why there is none.
fn versions() -> Vec<(Component, Result<Option<String>>)> {
    Component::ALL
        .into_iter()
        .map(|component| {
            let version = component::call(component, &["version"]).and_then(|reply| {
                reply
                    .map(|reply| {
                        reply.data["version"]
                            .as_str()
                            .map(str::to_owned)
                            .context("the reply has no version")
                    })
                    .transpose()
            });
            (component, version)
        })
        .collect()
}

fn describe_versions() -> (String, Value) {
    let mut text = String::new();
    let mut data = serde_json::Map::new();
    for (component, version) in versions() {
        let (shown, value) = match version {
            Ok(Some(version)) => (version.clone(), json!({ "version": version })),
            Ok(None) => ("not installed".into(), Value::Null),
            Err(error) => (
                format!("error: {error:#}"),
                json!({ "error": format!("{error:#}") }),
            ),
        };
        text.push_str(&format!("  {:<11} {shown}\n", component.program()));
        data.insert(component.id().into(), value);
    }
    (text, data.into())
}

fn version() -> Result<Report> {
    let own = env!("CARGO_PKG_VERSION");
    let (components, data) = describe_versions();
    Report::new(
        true,
        format!("veilctl {own}\n{components}"),
        json!({
            "version": own,
            "config_schema_version": config::SCHEMA_VERSION,
            "components": data,
        }),
    )
}

fn status(store: &Store) -> Result<Report> {
    let name = store.active_name()?;
    let profile = name.as_ref().map(|name| store.load(name)).transpose()?;
    let mode = profile.as_ref().map(|profile| json!(profile.veil.mode));
    let (components, versions) = describe_versions();
    // A tunnel can be up without a profile, and the user has to know that.
    let tunnel = match component::call(Component::Cloak, &["status"]) {
        Ok(None) => json!({ "state": "not-installed" }),
        Ok(Some(reply)) => match reply.data["state"].as_str() {
            Some(state) => json!({
                "state": state,
                "endpoint": reply.data["endpoint"],
                "seconds_since_handshake": reply.data["seconds_since_handshake"],
            }),
            None => json!({ "state": "unknown", "error": reply.data["error"] }),
        },
        Err(error) => json!({ "state": "unknown", "error": format!("{error:#}") }),
    };
    let mut shown = tunnel["state"].as_str().unwrap_or_default().to_owned();
    for key in ["error", "endpoint"] {
        if let Some(detail) = tunnel[key].as_str() {
            shown.push_str(&format!(" ({detail})"));
        }
    }
    let text = format!(
        "profile: {}\nmode: {}\ntunnel: {shown}\ncomponents:\n{components}",
        name.as_deref().unwrap_or("none; run: veilctl init"),
        mode.as_ref().and_then(Value::as_str).unwrap_or("none"),
    );
    let data = json!({
        "profile": name,
        "mode": mode,
        "tunnel": tunnel,
        "components": versions,
    });
    Report::new(true, text, data)
}

#[derive(Serialize)]
struct Finding {
    check: &'static str,
    ok: bool,
    detail: String,
}

impl Finding {
    fn from_result(check: &'static str, result: Result<String>) -> Self {
        Self {
            check,
            ok: result.is_ok(),
            detail: result.unwrap_or_else(|error| format!("{error:#}")),
        }
    }
}

fn doctor(store: &Store) -> Result<Report> {
    let profile = store.active();
    let mut findings = vec![Finding::from_result(
        "profile",
        match &profile {
            Ok(profile) => Ok(format!("{} is valid", profile.veil.profile)),
            Err(error) => Err(anyhow::anyhow!("{error:#}")),
        },
    )];
    if let Ok(profile) = &profile {
        findings.push(Finding::from_result("mode", check_mode(profile.veil.mode)));
        if profile.veil.mode.uses_tunnel() {
            findings.extend(cloak_findings(store, profile));
        }
        if profile.dns.mode == DnsMode::Tunnel {
            findings.push(Finding {
                check: "umbra",
                ok: true,
                detail: "runs at the gateway; its settings cannot be checked from here".into(),
            });
        } else {
            findings.extend(umbra_findings(store, profile));
        }
    }
    let mut text = String::new();
    for finding in &findings {
        let mark = if finding.ok { "ok   " } else { "FAIL " };
        text.push_str(&format!("{mark} {}: {}\n", finding.check, finding.detail));
    }
    let ok = findings.iter().all(|finding| finding.ok);
    Report::new(ok, text, json!({ "checks": findings }))
}

fn umbra_findings(store: &Store, profile: &Profile) -> Vec<Finding> {
    let reply = match umbra(store, &["status"]) {
        Ok(reply) => reply,
        Err(error) => return vec![Finding::from_result("umbra service", Err(error))],
    };
    vec![
        Finding {
            check: "umbra service",
            ok: reply.ok,
            detail: state_of(&reply),
        },
        Finding::from_result(
            "umbra settings",
            compare_umbra(profile, &reply.data["settings"]),
        ),
    ]
}

fn cloak_findings(store: &Store, profile: &Profile) -> Vec<Finding> {
    let reply = match cloak(store, &["status"]) {
        Ok(reply) => reply,
        Err(error) => return vec![Finding::from_result("tunnel", Err(error))],
    };
    vec![
        Finding {
            check: "tunnel",
            ok: reply.ok && reply.data["state"] == "connected",
            detail: state_of(&reply),
        },
        Finding::from_result(
            "cloak settings",
            compare_cloak(profile, &reply.data["settings"]),
        ),
    ]
}

/// The most useful description of a component's state.
fn state_of(reply: &Reply) -> String {
    ["problem", "error", "state"]
        .iter()
        .find_map(|key| reply.data[*key].as_str())
        .unwrap_or("unknown")
        .to_owned()
}

fn check_mode(mode: Mode) -> Result<String> {
    match mode {
        Mode::DnsOnly => Ok("dns-only; application traffic is not tunneled".into()),
        Mode::FullTunnel => Ok("full-tunnel".into()),
        _ => anyhow::bail!("this mode does not work yet, so its protection is not active"),
    }
}

/// Compares what the profile expects with what Cloak reports.
fn compare_cloak(profile: &Profile, actual: &Value) -> Result<String> {
    ensure!(actual.is_object(), "Cloak did not report its settings");
    let mut expected = serde_json::to_value(&profile.cloak)?;
    expected["endpoint"] = json!(profile.relay.as_ref().map(|relay| &relay.endpoint));
    expected["intercept_standard_dns"] = json!(profile.dns.intercept_standard_dns);
    compare(
        &expected,
        actual,
        &[
            "endpoint",
            "kill_switch",
            "ipv4",
            "ipv6",
            "restore_network_on_disconnect",
            "intercept_standard_dns",
        ],
    )
}

/// Compares what the profile expects with what Umbra reports.
fn compare_umbra(profile: &Profile, actual: &Value) -> Result<String> {
    ensure!(actual.is_object(), "Umbra did not report its settings");
    compare(
        &serde_json::to_value(&profile.umbra)?,
        actual,
        &["mode", "dnssec", "cache", "query_logging", "filtering"],
    )
}

fn compare(expected: &Value, actual: &Value, keys: &[&str]) -> Result<String> {
    let mut differences = Vec::new();
    for key in keys {
        if expected[key] != actual[key] {
            differences.push(format!(
                "{key} is {} but the profile expects {}",
                actual[key], expected[key]
            ));
        }
    }
    ensure!(differences.is_empty(), "{}", differences.join("; "));
    Ok("match the profile".into())
}

#[cfg(test)]
mod tests {
    use super::*;
    use clap::CommandFactory;

    #[test]
    fn command_line_definition_is_consistent() {
        Cli::command().debug_assert();
    }

    #[test]
    fn reports_umbra_settings_that_differ() {
        let profile = Profile::dns_only("default");
        let mut actual = json!({
            "mode": "recursive", "dnssec": true, "cache": true,
            "query_logging": false, "filtering": false,
        });
        compare_umbra(&profile, &actual).unwrap();
        actual["query_logging"] = json!(true);
        let error = compare_umbra(&profile, &actual).unwrap_err().to_string();
        assert_eq!(error, "query_logging is true but the profile expects false");
        assert!(compare_umbra(&profile, &Value::Null).is_err());
    }

    #[test]
    fn reports_cloak_settings_that_differ() {
        let profile = Profile::parse(include_str!("../examples/full-tunnel.toml")).unwrap();
        let mut actual = json!({
            "endpoint": "203.0.113.10:51820", "kill_switch": true, "ipv4": true, "ipv6": true,
            "restore_network_on_disconnect": true, "intercept_standard_dns": true,
        });
        compare_cloak(&profile, &actual).unwrap();
        actual["kill_switch"] = json!(false);
        let error = compare_cloak(&profile, &actual).unwrap_err().to_string();
        assert_eq!(error, "kill_switch is false but the profile expects true");
        // A setting that Cloak does not report is not assumed to be right.
        assert!(compare_cloak(&profile, &json!({})).is_err());
    }
}
