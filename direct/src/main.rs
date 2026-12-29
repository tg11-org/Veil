//! `veil-direct`: connects the Windows PCs of a Veil group directly, next to
//! the stock WireGuard app.

#[cfg(windows)]
mod windows;

fn main() -> std::process::ExitCode {
    #[cfg(windows)]
    return windows::main();
    #[cfg(not(windows))]
    {
        eprintln!("veil-direct works only on Windows so far");
        std::process::ExitCode::from(69)
    }
}
