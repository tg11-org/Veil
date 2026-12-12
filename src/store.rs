//! Profiles on disk: `<dir>/profiles/<name>.toml`, and `<dir>/active`.

use std::fs;
use std::io::{self, Write};
use std::path::{Path, PathBuf};

use anyhow::{Context, Result, bail, ensure};

use crate::config::{Profile, check_name};

pub struct Store {
    dir: PathBuf,
}

impl Store {
    pub fn new(dir: Option<PathBuf>) -> Result<Self> {
        let dir = match dir {
            Some(dir) => dir,
            None => default_dir()?,
        };
        Ok(Self { dir })
    }

    pub fn dir(&self) -> &Path {
        &self.dir
    }

    pub fn path(&self, name: &str) -> PathBuf {
        self.dir.join("profiles").join(format!("{name}.toml"))
    }

    pub fn names(&self) -> Result<Vec<String>> {
        let entries = match fs::read_dir(self.dir.join("profiles")) {
            Ok(entries) => entries,
            Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(vec![]),
            Err(error) => return Err(error).context("cannot list profiles"),
        };
        let mut names = Vec::new();
        for entry in entries {
            let path = entry?.path();
            if path.extension().is_some_and(|e| e == "toml")
                && let Some(name) = path.file_stem().and_then(|s| s.to_str())
                && check_name(name).is_ok()
            {
                names.push(name.to_owned());
            }
        }
        names.sort();
        Ok(names)
    }

    /// The selected profile name, or `None` before `veilctl init`.
    pub fn active_name(&self) -> Result<Option<String>> {
        match fs::read_to_string(self.dir.join("active")) {
            Ok(text) => {
                let name = text.trim().to_owned();
                check_name(&name).context("the active profile file is damaged")?;
                Ok(Some(name))
            }
            Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(None),
            Err(error) => Err(error).context("cannot read the active profile"),
        }
    }

    pub fn load(&self, name: &str) -> Result<Profile> {
        check_name(name)?;
        let profile = Profile::load(&self.path(name))?;
        ensure!(
            profile.veil.profile == name,
            "{} contains a profile named {:?}; the two names must match",
            self.path(name).display(),
            profile.veil.profile
        );
        Ok(profile)
    }

    pub fn active(&self) -> Result<Profile> {
        match self.active_name()? {
            Some(name) => self.load(&name),
            None => bail!("no profile is selected; run: veilctl init"),
        }
    }

    /// Saves a new profile. Never replaces an existing one.
    pub fn create(&self, profile: &Profile) -> Result<PathBuf> {
        let path = self.path(&profile.veil.profile);
        self.make_dirs()?;
        let mut file = match fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&path)
        {
            Ok(file) => file,
            Err(error) if error.kind() == io::ErrorKind::AlreadyExists => {
                bail!("profile {:?} already exists", profile.veil.profile)
            }
            Err(error) => {
                return Err(error).with_context(|| format!("cannot create {}", path.display()));
            }
        };
        file.write_all(profile.to_toml()?.as_bytes())?;
        Ok(path)
    }

    pub fn select(&self, name: &str) -> Result<()> {
        self.load(name)?;
        let staged = self.dir.join("active.new");
        fs::write(&staged, format!("{name}\n"))?;
        fs::rename(&staged, self.dir.join("active")).context("cannot select the profile")
    }

    fn make_dirs(&self) -> Result<()> {
        let profiles = self.dir.join("profiles");
        fs::create_dir_all(&profiles)
            .with_context(|| format!("cannot create {}", profiles.display()))?;
        // Profiles hold no secrets, but they do show which gateway is used.
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            fs::set_permissions(&self.dir, fs::Permissions::from_mode(0o700))?;
        }
        Ok(())
    }
}

fn default_dir() -> Result<PathBuf> {
    let var = |name| {
        std::env::var_os(name)
            .filter(|v| !v.is_empty())
            .map(PathBuf::from)
    };
    let base = if cfg!(windows) {
        var("APPDATA")
    } else {
        var("XDG_CONFIG_HOME").or_else(|| var("HOME").map(|home| home.join(".config")))
    };
    Ok(base
        .context("cannot find the user's configuration directory; pass --config-dir")?
        .join("veil"))
}
