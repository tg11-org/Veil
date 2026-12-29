//! The commands, the Windows service, and what the agent needs from Windows.

use std::ffi::OsString;
use std::fs;
use std::io::{self, BufRead, Write};
use std::net::{IpAddr, SocketAddr};
use std::path::{Path, PathBuf};
use std::process::{Command as Program, ExitCode};
use std::sync::mpsc::{self, Receiver};
use std::sync::{Arc, Mutex, PoisonError};
use std::thread;
use std::time::{Duration, Instant, SystemTime};

use anyhow::{Context, Result, anyhow, bail, ensure};
use clap::{Args, Parser, Subcommand};
use veil_direct::agent::{Agent, State, System};
use veil_direct::protocol::{self, Answer, Question};
use veil_direct::wg::{self, Peer, Wg};
use windows_service::service::{
    ServiceAccess, ServiceAction, ServiceActionType, ServiceControl, ServiceControlAccept,
    ServiceErrorControl, ServiceExitCode, ServiceFailureActions, ServiceFailureResetPeriod,
    ServiceInfo, ServiceStartType, ServiceState, ServiceStatus, ServiceType,
};
use windows_service::service_control_handler::{self, ServiceControlHandlerResult};
use windows_service::service_manager::{ServiceManager, ServiceManagerAccess};
use windows_service::{define_windows_service, service_dispatcher};

const SERVICE: &str = "VeilDirect";
const MAX_LOG: u64 = 256 * 1024;
const ERROR_SERVICE_DOES_NOT_EXIST: i32 = 1060;
/// How often to check that Windows passes no direct packets on to others.
const CHECK_EVERY: Duration = Duration::from_secs(30);

#[derive(Parser)]
#[command(name = "veil-direct", version)]
/// Connects the PCs of your Veil group directly, next to the WireGuard app
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Subcommand)]
enum Command {
    /// Turn direct connections on for this PC
    Enable {
        #[command(flatten)]
        options: Options,
        /// Agree without a question that your group learns this PC's address
        #[arg(long)]
        yes: bool,
    },
    /// Turn direct connections off, and remove the service
    Disable,
    /// Show which devices are reached directly
    Status,
    /// Used by Windows to start the service
    #[command(hide = true)]
    Service(Options),
}

/// Windows' ERROR_VIRUS_INFECTED.
const BLOCKED_BY_ANTIVIRUS: i32 = 225;

#[derive(Args, Clone)]
struct Options {
    /// Name of the tunnel in the WireGuard app. Needed only if several are active
    #[arg(long)]
    tunnel: Option<String>,
    /// The gateway's address inside the tunnel. Usually found automatically
    #[arg(long)]
    gateway: Option<IpAddr>,
    #[arg(long, default_value_t = protocol::PORT)]
    port: u16,
}

pub fn main() -> ExitCode {
    let done = match Cli::parse().command {
        Command::Enable { options, yes } => enable(options, yes),
        Command::Disable => disable(),
        Command::Status => status(),
        Command::Service(_) => service_dispatcher::start(SERVICE, ffi_service_main)
            .context("only Windows can use this"),
    };
    match done {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("veil-direct: {error:#}");
            ExitCode::FAILURE
        }
    }
}

// --- files -------------------------------------------------------------------

fn program_files() -> PathBuf {
    std::env::var_os("ProgramFiles").map_or_else(|| r"C:\Program Files".into(), PathBuf::from)
}

/// Only administrators can write here. The service runs as the system, so
/// nobody else may change its program or its files.
fn folder() -> PathBuf {
    program_files().join("Veil")
}

fn state_file() -> PathBuf {
    folder().join("direct-state.json")
}

fn load_state() -> Option<State> {
    serde_json::from_str(&fs::read_to_string(state_file()).ok()?).ok()
}

fn save_state(state: &State) -> Result<()> {
    let file = state_file();
    let staged = file.with_extension("new");
    fs::write(&staged, serde_json::to_string(state)?)
        .and_then(|()| fs::rename(&staged, &file))
        .with_context(|| format!("cannot write {}", file.display()))
}

/// Seconds since 1970 as a date and time in UTC.
fn date(seconds: u64) -> String {
    let (days, rest) = (seconds / 86400, seconds % 86400);
    // Counts from March 1 of the year 0, so that leap days come last.
    let shifted = days + 719_468;
    let era = shifted / 146_097;
    let day_of_era = shifted % 146_097;
    let year_of_era =
        (day_of_era - day_of_era / 1460 + day_of_era / 36_524 - day_of_era / 146_096) / 365;
    let day_of_year = day_of_era - (365 * year_of_era + year_of_era / 4 - year_of_era / 100);
    let shifted_month = (5 * day_of_year + 2) / 153;
    let day = day_of_year - (153 * shifted_month + 2) / 5 + 1;
    let month = if shifted_month < 10 {
        shifted_month + 3
    } else {
        shifted_month - 9
    };
    let year = year_of_era + era * 400 + u64::from(month <= 2);
    let (hour, minute, second) = (rest / 3600, rest / 60 % 60, rest % 60);
    format!("{year}-{month:02}-{day:02} {hour:02}:{minute:02}:{second:02} UTC")
}

/// Has tunnel addresses only, never where a device is.
fn log(message: &str) {
    let file = folder().join("direct.log");
    if fs::metadata(&file).is_ok_and(|metadata| metadata.len() > MAX_LOG) {
        let _ = fs::rename(&file, file.with_extension("old.log"));
    }
    let now = SystemTime::now().duration_since(SystemTime::UNIX_EPOCH);
    let now = date(now.unwrap_or_default().as_secs());
    let file = fs::OpenOptions::new().append(true).create(true).open(file);
    if let Ok(mut file) = file {
        let _ = writeln!(file, "{now}  {message}");
    }
}

// --- what the agent needs ----------------------------------------------------

/// Checks in the background, because PowerShell takes about a second.
struct Isolation(Arc<Mutex<Option<(Instant, bool)>>>);

/// Whether Windows keeps packets from the tunnel to the tunnel's own address.
/// It does by default. Internet sharing, for example, changes that.
fn check_isolation(tunnel: &str) -> Result<bool> {
    let system = std::env::var_os("SystemRoot").context("SystemRoot is not set")?;
    let shell = Path::new(&system).join(r"System32\WindowsPowerShell\v1.0\powershell.exe");
    let text = wg::run(
        Program::new(shell)
            .args(["-NoProfile", "-NonInteractive", "-Command"])
            .arg(
                "$ErrorActionPreference = 'Stop'; \
                 Get-NetIPInterface -InterfaceAlias $env:VEIL_TUNNEL | \
                 ForEach-Object { \"$($_.Forwarding) $($_.WeakHostReceive)\" }",
            )
            .env("VEIL_TUNNEL", tunnel),
    )?;
    let mut lines = text.lines().map(str::trim).filter(|line| !line.is_empty());
    let mut found = lines.clone();
    Ok(found.next().is_some() && lines.all(|line| line == "Disabled Disabled"))
}

impl Isolation {
    fn watch(tunnel: String) -> Self {
        let result: Arc<Mutex<Option<(Instant, bool)>>> = Arc::default();
        let shared = Arc::downgrade(&result);
        thread::spawn(move || {
            let mut before = None;
            while let Some(shared) = shared.upgrade() {
                let known = *shared.lock().unwrap_or_else(PoisonError::into_inner);
                if known.is_none_or(|(at, _)| at.elapsed() > CHECK_EVERY) {
                    let started = Instant::now();
                    // The tunnel is missing while it is turned off.
                    let isolated = check_isolation(&tunnel).ok();
                    if isolated == Some(false) && before != isolated {
                        log(
                            "Windows passes packets from this tunnel on to other networks \
                             (forwarding), so this PC uses only the gateway",
                        );
                    }
                    before = isolated;
                    let result = (started, isolated == Some(true));
                    *shared.lock().unwrap_or_else(PoisonError::into_inner) = Some(result);
                }
                drop(shared);
                thread::sleep(Duration::from_secs(1));
            }
        });
        Self(result)
    }

    fn forget(&self) {
        *self.0.lock().unwrap_or_else(PoisonError::into_inner) = None;
    }

    fn is_isolated(&self) -> bool {
        let known = *self.0.lock().unwrap_or_else(PoisonError::into_inner);
        known.is_some_and(|(at, isolated)| isolated && at.elapsed() < 2 * CHECK_EVERY)
    }
}

struct Windows {
    wg: Wg,
    gateway: SocketAddr,
    isolation: Isolation,
    saved: Option<State>,
}

/// The addresses of the tunnel, or of everything else.
fn addresses(tunnel: &str, own: bool) -> Result<Vec<(String, IpAddr)>> {
    let all = if_addrs::get_if_addrs().context("cannot read the network addresses")?;
    Ok(all
        .into_iter()
        .filter(|interface| (interface.name == tunnel) == own && !interface.is_loopback())
        .map(|interface| (interface.name.clone(), interface.ip()))
        .collect())
}

/// Asks over the tunnel only. In a network that uses the same addresses as
/// the tunnel, another computer could otherwise pretend to be the gateway.
fn ask(tunnel: &str, gateway: SocketAddr, question: &Question) -> Result<Answer> {
    let stream = protocol::connect(gateway)?;
    let source = stream.local_addr()?.ip();
    let own = addresses(tunnel, true)?;
    ensure!(
        own.iter().any(|(_, address)| *address == source),
        "this network uses the same addresses as the tunnel"
    );
    protocol::ask(&stream, question)
}

impl System for Windows {
    fn now(&self) -> Instant {
        Instant::now()
    }

    fn peers(&mut self) -> Result<std::collections::BTreeMap<String, Peer>> {
        self.wg.peers()
    }

    fn set(&mut self, arguments: &[String]) -> Result<()> {
        self.wg.set(arguments)
    }

    fn own_addresses(&mut self) -> Result<Vec<IpAddr>> {
        let own = addresses(&self.wg.tunnel, true)?;
        Ok(own.into_iter().map(|(_, address)| address).collect())
    }

    fn local_endpoints(&mut self) -> Result<Vec<SocketAddr>> {
        let port = self.wg.listen_port()?;
        let mut found = addresses(&self.wg.tunnel, false)?;
        found.retain(|(_, address)| matches!(address, IpAddr::V4(v4) if v4.is_private()));
        // Virtual machines and WSL last, because others cannot reach those.
        found.sort_by_key(|(name, _)| name.starts_with("vEthernet") || name.contains("VirtualBox"));
        found.truncate(4);
        let places = found.into_iter();
        Ok(places
            .map(|(_, address)| SocketAddr::new(address, port))
            .collect())
    }

    fn is_isolated(&mut self) -> bool {
        self.isolation.is_isolated()
    }

    fn tunnel_restarted(&mut self) {
        self.isolation.forget();
    }

    fn ask(&mut self, question: &Question) -> Result<Answer> {
        ask(&self.wg.tunnel, self.gateway, question)
    }

    fn save(&mut self, state: &State) -> Result<()> {
        if self.saved.as_ref() != Some(state) {
            save_state(state)?;
            self.saved = Some(state.clone());
        }
        Ok(())
    }

    fn log(&mut self, message: &str) {
        log(message);
    }
}

fn wireguard(tunnel: &str) -> Wg {
    Wg {
        program: program_files().join(r"WireGuard\wg.exe"),
        tunnel: tunnel.to_owned(),
    }
}

// --- the service -------------------------------------------------------------

define_windows_service!(ffi_service_main, service_main);

fn service_main(_: Vec<OsString>) {
    if let Err(error) = serve() {
        log(&format!("stopped: {error:#}"));
    }
}

fn serve() -> Result<()> {
    let (stop, stopped) = mpsc::channel();
    let handler = move |event| match event {
        ServiceControl::Interrogate => ServiceControlHandlerResult::NoError,
        ServiceControl::Stop | ServiceControl::Shutdown => {
            let _ = stop.send(());
            ServiceControlHandlerResult::NoError
        }
        _ => ServiceControlHandlerResult::NotImplemented,
    };
    let handle = service_control_handler::register(SERVICE, handler)?;
    let report = |state, exit| {
        let accepted = ServiceControlAccept::STOP | ServiceControlAccept::SHUTDOWN;
        handle.set_service_status(ServiceStatus {
            service_type: ServiceType::OWN_PROCESS,
            current_state: state,
            controls_accepted: accepted,
            exit_code: ServiceExitCode::ServiceSpecific(exit),
            checkpoint: 0,
            wait_hint: Duration::from_secs(10),
            process_id: None,
        })
    };
    report(ServiceState::Running, 0)?;
    let done = work(&stopped);
    // With an error, Windows starts the service again.
    report(ServiceState::Stopped, u32::from(done.is_err()))?;
    done
}

fn work(stopped: &Receiver<()>) -> Result<()> {
    let Command::Service(options) = Cli::parse().command else {
        bail!("wrong arguments");
    };
    let tunnel = options.tunnel.context("no tunnel")?;
    let gateway = options.gateway.context("no gateway")?;
    log(&format!("started for the tunnel {tunnel}"));
    let system = Windows {
        wg: wireguard(&tunnel),
        gateway: SocketAddr::new(gateway, options.port),
        isolation: Isolation::watch(tunnel),
        saved: None,
    };
    Agent::new(system, gateway, load_state().unwrap_or_default()).run(stopped);
    log("stopped");
    Ok(())
}

// --- commands ----------------------------------------------------------------

fn manager(access: ServiceManagerAccess) -> Result<ServiceManager> {
    ServiceManager::local_computer(None::<&str>, access).map_err(|error| {
        anyhow!("{error}; open PowerShell with \"Run as administrator\" and try again")
    })
}

fn is_missing(error: &windows_service::Error) -> bool {
    matches!(error, windows_service::Error::Winapi(error)
        if error.raw_os_error() == Some(ERROR_SERVICE_DOES_NOT_EXIST))
}

/// The rules of the WireGuard app. No name can be mistaken for an option or a
/// pattern.
fn check_tunnel_name(name: &str) -> Result<()> {
    ensure!(
        (1..=32).contains(&name.len())
            && !name.starts_with('-')
            && name
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"_=+.-".contains(&b)),
        "{name:?} is not a name of a tunnel"
    );
    Ok(())
}

fn find_tunnel(wanted: Option<String>) -> Result<String> {
    let active = wireguard("")
        .tunnels()
        .context("is the WireGuard app installed?")?;
    let name = match (wanted, active.as_slice()) {
        (Some(name), _) if active.contains(&name) => name,
        (Some(name), _) => bail!("the tunnel {name:?} is not active in the WireGuard app"),
        (None, [one]) => one.clone(),
        (None, []) => bail!("activate your Veil tunnel in the WireGuard app first"),
        (None, _) => bail!(
            "several tunnels are active; choose one with --tunnel: {}",
            active.join(", ")
        ),
    };
    check_tunnel_name(&name)?;
    Ok(name)
}

/// Veil gateways have the first address of the tunnel's network.
fn find_gateway(tunnel: &str) -> Result<IpAddr> {
    let own = addresses(tunnel, true)?;
    own.iter()
        .find_map(|(_, address)| match address {
            IpAddr::V4(address) => {
                let [a, b, c, _] = address.octets();
                Some(IpAddr::from([a, b, c, 1]))
            }
            IpAddr::V6(_) => None,
        })
        .context("the tunnel has no IPv4 address; use --gateway")
}

fn agree() -> Result<()> {
    println!(
        "Direct connections make traffic between the PCs of your group faster, because\n\
         it no longer takes the way over the server.\n\n\
         The other PCs in your group that turn this on will learn this PC's home\n\
         internet address, and you will learn theirs. It tells roughly where someone\n\
         is. PCs behind the same router also learn each other's local address.\n\
         Everyone else, and devices that do not turn this on, learn nothing.\n\n\
         To turn it off again, use \"disable\" in place of \"enable\".\n"
    );
    print!("Type yes to turn it on: ");
    io::stdout().flush()?;
    let mut line = String::new();
    io::stdin().lock().read_line(&mut line)?;
    ensure!(
        line.trim().eq_ignore_ascii_case("yes"),
        "nothing was changed"
    );
    Ok(())
}

/// The folder is not in the PATH, and the two shells need different commands.
fn how_to_run(command: &str) -> String {
    let program = folder().join("veil-direct.exe");
    let program = program.display();
    format!(
        "  PowerShell:      & \"{program}\" {command}\n  Command Prompt:  \"{program}\" {command}"
    )
}

fn enable(options: Options, yes: bool) -> Result<()> {
    let access = ServiceManagerAccess::CONNECT | ServiceManagerAccess::CREATE_SERVICE;
    let manager = manager(access)?;
    let tunnel = find_tunnel(options.tunnel)?;
    let gateway = match options.gateway {
        Some(gateway) => gateway,
        None => find_gateway(&tunnel)?,
    };
    if !yes {
        agree()?;
    }
    remove_service(&manager)?;

    // A copy, because a program in the Downloads folder could be replaced by
    // any other program, and would then run with all rights.
    let program = folder().join("veil-direct.exe");
    let this = std::env::current_exe()?;
    fs::create_dir_all(folder())
        .and_then(|()| {
            if this != program {
                fs::copy(&this, &program)?;
            }
            Ok(())
        })
        .with_context(|| format!("cannot copy the program to {}", program.display()))?;
    let arguments = [
        "service",
        "--tunnel",
        &tunnel,
        "--gateway",
        &gateway.to_string(),
        "--port",
        &options.port.to_string(),
    ];
    let service = manager.create_service(
        &ServiceInfo {
            name: SERVICE.into(),
            display_name: "Veil direct connections".into(),
            service_type: ServiceType::OWN_PROCESS,
            start_type: ServiceStartType::AutoStart,
            error_control: ServiceErrorControl::Normal,
            executable_path: program,
            launch_arguments: arguments.iter().map(OsString::from).collect(),
            dependencies: Vec::new(),
            account_name: None,
            account_password: None,
        },
        ServiceAccess::START | ServiceAccess::CHANGE_CONFIG,
    )?;
    service.set_description(
        "Connects the PCs of your Veil group directly. Turn off with: veil-direct.exe disable",
    )?;
    // A killed service leaves direct peers behind, and removes them when it
    // starts again. Windows needs the right to start for this action.
    let restart = ServiceAction {
        action_type: ServiceActionType::Restart,
        delay: Duration::from_secs(1),
    };
    service.update_failure_actions(ServiceFailureActions {
        reset_period: ServiceFailureResetPeriod::After(Duration::from_secs(3600)),
        reboot_msg: None,
        command: None,
        actions: Some(vec![restart; 3]),
    })?;
    service.set_failure_actions_on_non_crash_failures(true)?;
    if let Err(error) = service.start::<&str>(&[]) {
        drop(service);
        remove_service(&manager).context("the service does not start and cannot be removed")?;
        if let windows_service::Error::Winapi(error) = &error
            && error.raw_os_error() == Some(BLOCKED_BY_ANTIVIRUS)
        {
            bail!(
                "the antivirus program of this PC blocked veil-direct, so direct connections are off"
            );
        }
        return Err(error).context("the service does not start, so direct connections are off");
    }
    println!("Direct connections are on for the tunnel {tunnel}.");

    let place = SocketAddr::new(gateway, options.port);
    match protocol::connect(place) {
        Ok(_) => println!(
            "See which PCs are connected directly:\n{}",
            how_to_run("status")
        ),
        Err(_) => println!(
            "The server at {gateway} does not offer them yet, so nothing changes until it does."
        ),
    }
    Ok(())
}

/// Returns whether there was a service.
fn remove_service(manager: &ServiceManager) -> Result<bool> {
    let access = ServiceAccess::STOP | ServiceAccess::QUERY_STATUS | ServiceAccess::DELETE;
    let service = match manager.open_service(SERVICE, access) {
        Ok(service) => service,
        Err(error) if is_missing(&error) => return Ok(false),
        Err(error) => return Err(error.into()),
    };
    // First, so that Windows does not start it again.
    service.delete()?;
    let started = Instant::now();
    while service.query_status()?.current_state != ServiceState::Stopped {
        ensure!(
            started.elapsed() < Duration::from_secs(30),
            "the service does not stop; restart Windows to finish"
        );
        // Fails while the service is already stopping.
        let _ = service.stop();
        thread::sleep(Duration::from_millis(200));
    }
    drop(service);
    while started.elapsed() < Duration::from_secs(30) {
        match manager.open_service(SERVICE, ServiceAccess::QUERY_STATUS) {
            Err(error) if is_missing(&error) => return Ok(true),
            _ => thread::sleep(Duration::from_millis(200)),
        }
    }
    bail!("Windows still uses the service; close the Services window and try again")
}

fn disable() -> Result<()> {
    let existed = remove_service(&manager(ServiceManagerAccess::CONNECT)?)?;
    let left = load_state().unwrap_or_default().added;
    if !left.is_empty() {
        // The service could not remove them, for example because it was killed.
        println!("Turn the tunnel off and on once in the WireGuard app to finish.");
    }
    for file in ["direct-state.json", "direct.log", "direct.old.log"] {
        let _ = fs::remove_file(folder().join(file));
    }
    if existed {
        println!("Direct connections are off. All traffic uses the server again.");
    } else {
        println!("Direct connections were not on.");
    }
    println!("You can delete the folder {}.", folder().display());
    Ok(())
}

fn status() -> Result<()> {
    let manager = manager(ServiceManagerAccess::CONNECT)?;
    let service = match manager.open_service(SERVICE, ServiceAccess::QUERY_STATUS) {
        Err(error) if is_missing(&error) => {
            println!("Direct connections are off.");
            return Ok(());
        }
        service => service?,
    };
    if service.query_status()?.current_state != ServiceState::Running {
        println!("Direct connections are on, but the service does not run.");
        return Ok(());
    }
    println!("Direct connections are on.");
    let state = load_state().unwrap_or_default();
    if state.direct.is_empty() {
        println!("No other PC of your group takes part at the moment.");
    }
    for (address, direct) in state.direct {
        let way = if direct {
            "direct"
        } else {
            "over the server (looking for a direct way)"
        };
        println!("  {address}: {way}");
    }
    println!("Details: {}", folder().join("direct.log").display());
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn commands_for_both_shells() {
        let text = how_to_run("status");
        assert!(text.contains(r#"& ""#), "{text}");
        assert_eq!(
            text.matches(r#"\Veil\veil-direct.exe" status"#).count(),
            2,
            "{text}"
        );
    }

    #[test]
    fn dates_are_correct() {
        assert_eq!(date(0), "1970-01-01 00:00:00 UTC");
        assert_eq!(date(951_782_400), "2000-02-29 00:00:00 UTC");
        assert_eq!(date(1_798_761_599), "2026-12-31 23:59:59 UTC");
    }

    #[test]
    fn tunnel_names_are_harmless() {
        check_tunnel_name("relay0.tg11.org").unwrap();
        for bad in ["", "-x", "a b", "*", "a\"b", &"a".repeat(33)] {
            assert!(check_tunnel_name(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn unknown_tunnels_do_not_count_as_isolated() {
        assert!(!check_isolation("no-such-tunnel").unwrap_or(false));
    }
}
