//! Runs the real `veilctl` program against temporary directories.

use std::path::Path;
use std::process::Command;

use serde_json::Value;
use tempfile::TempDir;

struct Output {
    code: i32,
    json: Value,
}

/// Runs veilctl with no components installed, unless `components` is given.
fn veilctl(dir: &Path, components: Option<&Path>, args: &[&str]) -> Output {
    let nowhere = dir.join("no-components");
    let output = Command::new(env!("CARGO_BIN_EXE_veilctl"))
        .env("VEIL_COMPONENT_DIR", components.unwrap_or(&nowhere))
        .arg("--config-dir")
        .arg(dir.join("config"))
        .arg("--json")
        .args(args)
        .output()
        .unwrap();
    let json: Value = serde_json::from_slice(&output.stdout).unwrap();
    assert_eq!(json["contract_version"], 1);
    assert_eq!(json["component"], "veil");
    assert_eq!(json["ok"], output.status.success());
    Output {
        code: output.status.code().unwrap(),
        json,
    }
}

#[test]
fn unavailable_commands_never_report_success() {
    let dir = TempDir::new().unwrap();
    for args in [
        &["relay", "test"][..],
        &["service", "start"],
        &["service", "stop"],
        &["service", "restart"],
    ] {
        let output = veilctl(dir.path(), None, args);
        assert_eq!(output.code, 69, "{args:?}");
        assert_eq!(output.json["data"]["unavailable"], true, "{args:?}");
    }
}

#[test]
fn profile_life_cycle() {
    let dir = TempDir::new().unwrap();
    let run = |args: &[&str]| veilctl(dir.path(), None, args);

    assert_eq!(run(&["config", "validate"]).code, 1);
    assert_eq!(run(&["init"]).code, 0);
    assert_eq!(run(&["init"]).code, 1, "init must not overwrite");
    assert_eq!(run(&["config", "validate"]).code, 0);

    assert_eq!(run(&["profile", "create", "travel"]).code, 0);
    assert_eq!(run(&["profile", "create", "travel"]).code, 1);
    assert_eq!(run(&["profile", "create", "../escape"]).code, 1);
    assert_eq!(run(&["profile", "select", "missing"]).code, 1);
    assert_eq!(run(&["profile", "select", "travel"]).code, 0);
    let list = run(&["profile", "list"]).json;
    assert_eq!(list["data"]["active"], "travel");
    assert_eq!(
        list["data"]["profiles"],
        serde_json::json!(["default", "travel"])
    );

    let file = dir.path().join("exported.toml");
    let file = file.to_str().unwrap();
    assert_eq!(run(&["config", "export", "--output", file]).code, 0);
    assert_eq!(run(&["config", "export", "--output", file]).code, 1);
    assert_eq!(
        run(&["config", "import", file]).code,
        1,
        "the name is taken"
    );
    let text = std::fs::read_to_string(file).unwrap();
    std::fs::write(file, text.replace("travel", "copy")).unwrap();
    assert_eq!(run(&["config", "import", file]).code, 0);
    assert_eq!(run(&["profile", "list"]).json["data"]["active"], "travel");
}

#[test]
fn missing_components_are_reported() {
    let dir = TempDir::new().unwrap();
    veilctl(dir.path(), None, &["init"]);
    let version = veilctl(dir.path(), None, &["version"]);
    assert_eq!(version.code, 0);
    assert_eq!(version.json["data"]["components"]["umbra"], Value::Null);
    assert_eq!(veilctl(dir.path(), None, &["doctor"]).code, 1);
    assert_eq!(veilctl(dir.path(), None, &["dns", "status"]).code, 1);
}

#[cfg(unix)]
mod with_fake_components {
    use super::*;
    use std::os::unix::fs::PermissionsExt;

    fn install_program(dir: &Path, name: &str, script: &str) {
        let program = dir.join(name);
        std::fs::write(&program, format!("#!/bin/sh\n{script}\n")).unwrap();
        std::fs::set_permissions(&program, std::fs::Permissions::from_mode(0o755)).unwrap();
    }

    fn install(dir: &Path, reply: &str, exit: i32) {
        install_program(dir, "veil-umbra", &format!("echo '{reply}'\nexit {exit}"));
    }

    /// A Cloak that records its arguments and always succeeds.
    fn install_cloak(dir: &Path, kill_switch: bool) {
        let reply = serde_json::json!({
            "contract_version": 1, "component": "cloak", "ok": true,
            "data": { "state": "connected", "settings": {
                "endpoint": "203.0.113.10:51820", "kill_switch": kill_switch,
                "ipv4": true, "ipv6": true, "restore_network_on_disconnect": true,
                "intercept_standard_dns": true,
            }},
        });
        let calls = dir.join("calls");
        install_program(
            dir,
            "veil-cloak",
            &format!("echo \"$*\" >>'{}'\necho '{reply}'", calls.display()),
        );
    }

    #[test]
    fn connects_only_with_the_protection_of_the_profile() {
        let dir = TempDir::new().unwrap();
        let run = |args: &[&str]| veilctl(dir.path(), Some(dir.path()), args);
        let calls = || std::fs::read_to_string(dir.path().join("calls")).unwrap();
        install_cloak(dir.path(), false);

        run(&["init"]);
        let output = run(&["connect"]);
        assert_eq!(output.code, 1, "the profile is dns-only");

        let example = concat!(env!("CARGO_MANIFEST_DIR"), "/examples/full-tunnel.toml");
        run(&["config", "import", example]);
        run(&["profile", "select", "full-tunnel"]);
        for command in ["connect", "reconnect"] {
            let output = run(&[command]);
            assert_eq!(output.code, 1);
            let error = output.json["data"]["error"].as_str().unwrap().to_owned();
            assert!(error.contains("kill_switch is false"), "{error}");
        }
        assert_eq!(run(&["doctor"]).code, 1);
        assert!(!calls().contains(" up") && !calls().contains("reconnect"));

        install_cloak(dir.path(), true);
        assert_eq!(run(&["connect"]).code, 0);
        assert_eq!(run(&["doctor"]).code, 0);
        assert!(calls().contains("--json up"));
        let status = run(&["status"]).json;
        assert_eq!(status["data"]["tunnel"]["state"], "connected");
        let list = run(&["relay", "list"]).json;
        assert_eq!(list["data"]["gateways"][0]["active"], true);

        // A damaged profile must not keep anyone from disconnecting.
        let profile = dir.path().join("config/profiles/full-tunnel.toml");
        std::fs::write(profile, "damaged").unwrap();
        assert_eq!(run(&["reconnect"]).code, 1);
        assert_eq!(run(&["disconnect"]).code, 0);
        assert!(calls().ends_with("--json down\n"));
    }

    const RUNNING: &str = r#"{"contract_version":1,"component":"umbra","ok":true,"data":{"state":"running","settings":{"mode":"recursive","dnssec":true,"cache":true,"query_logging":false,"filtering":false}}}"#;

    #[test]
    fn doctor_compares_settings() {
        let dir = TempDir::new().unwrap();
        let run = |args: &[&str]| veilctl(dir.path(), Some(dir.path()), args);
        install(dir.path(), RUNNING, 0);
        run(&["init"]);
        assert_eq!(run(&["doctor"]).code, 0);
        install(
            dir.path(),
            &RUNNING.replace("\"dnssec\":true", "\"dnssec\":false"),
            0,
        );
        assert_eq!(run(&["doctor"]).code, 1);
    }

    #[test]
    fn doctor_fails_for_modes_that_do_not_work_yet() {
        let dir = TempDir::new().unwrap();
        let run = |args: &[&str]| veilctl(dir.path(), Some(dir.path()), args);
        install(dir.path(), RUNNING, 0);
        let example = concat!(env!("CARGO_MANIFEST_DIR"), "/examples/full-tunnel.toml");
        let text = std::fs::read_to_string(example).unwrap();
        let file = dir.path().join("split.toml");
        let text = text
            .replace("\"full-tunnel\"", "\"split-tunnel\"")
            .replace("split_tunnel = false", "split_tunnel = true");
        std::fs::write(&file, text).unwrap();
        install_cloak(dir.path(), true);
        run(&["config", "import", file.to_str().unwrap()]);
        assert_eq!(run(&["profile", "select", "split-tunnel"]).code, 0);
        assert_eq!(run(&["doctor"]).code, 1);
        assert_eq!(run(&["connect"]).code, 69);
    }

    #[test]
    fn untrustworthy_replies_are_errors() {
        let dir = TempDir::new().unwrap();
        let run = || veilctl(dir.path(), Some(dir.path()), &["dns", "status"]);
        for (reply, exit) in [
            ("not json", 0),
            (
                &RUNNING.replace("\"contract_version\":1", "\"contract_version\":2"),
                0,
            ),
            (
                &RUNNING.replace("\"component\":\"umbra\"", "\"component\":\"relay\""),
                0,
            ),
            (RUNNING, 3),
        ] {
            install(dir.path(), reply, exit);
            assert_eq!(run().code, 1, "{reply}");
        }
        install(dir.path(), RUNNING, 0);
        assert_eq!(run().code, 0);
    }
}
