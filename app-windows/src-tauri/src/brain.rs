//! Supervised local Freefall brain lifecycle with CSPRNG owner token.

use std::net::TcpStream;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};

use serde::Serialize;
use zeroize::Zeroizing;

use crate::credentials::{collect_brain_env_keys, find_provider};
use crate::error::AppError;

pub const DEFAULT_BRAIN_PORT: u16 = 8765;

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct BrainStatus {
    pub running: bool,
    pub port: u16,
    pub provider: String,
    pub verified_owner: bool,
}

pub struct BrainSupervisor {
    child: Option<Child>,
    port: u16,
    provider: String,
    owner_token: Option<Zeroizing<String>>,
}

impl BrainSupervisor {
    pub fn new() -> Self {
        Self {
            child: None,
            port: DEFAULT_BRAIN_PORT,
            provider: "demo".to_string(),
            owner_token: None,
        }
    }

    pub fn status(&mut self) -> BrainStatus {
        self.reap_if_exited();
        BrainStatus {
            running: self.child.is_some(),
            port: self.port,
            provider: self.provider.clone(),
            verified_owner: self.owner_token.is_some() && self.child.is_some(),
        }
    }

    pub fn owner_token(&self) -> Option<&str> {
        self.owner_token.as_deref().map(String::as_str)
    }

    pub fn provider(&self) -> &str {
        &self.provider
    }

    pub fn port(&self) -> u16 {
        self.port
    }

    pub fn start(&mut self, provider_id: &str) -> Result<BrainStatus, AppError> {
        self.stop();
        let spec = find_provider(provider_id)?;
        let token = generate_owner_token()?;
        let port = pick_free_port(DEFAULT_BRAIN_PORT);

        let python_exe = resolve_python_executable()?;
        let mut cmd = Command::new(&python_exe);
        cmd.args([
            "-m",
            "freefall",
            "serve",
            "--host",
            "127.0.0.1",
            "--port",
            &port.to_string(),
            "--provider",
            spec.default_model,
            "--decider",
            "local",
            "--only-named-hosted",
        ])
        .env("FREEFALL_OWNER_TOKEN", token.as_str())
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());

        for (env_name, secret) in collect_brain_env_keys() {
            cmd.env(env_name, secret.as_str());
        }

        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            cmd.creation_flags(CREATE_NO_WINDOW);
        }

        let mut child = cmd
            .spawn()
            .map_err(|_| AppError::BrainStart("exécutable Python introuvable ou inaccessible".into()))?;

        // Wait up to 8 seconds for loopback port readiness.
        let deadline = Instant::now() + Duration::from_secs(8);
        let mut ready = false;
        while Instant::now() < deadline {
            if let Ok(Some(_)) = child.try_wait() {
                return Err(AppError::BrainStart(
                    "le processus brain s'est arrêté avant d'écouter".into(),
                ));
            }
            if TcpStream::connect_timeout(
                &std::net::SocketAddr::from(([127, 0, 0, 1], port)),
                Duration::from_millis(120),
            )
            .is_ok()
            {
                ready = true;
                break;
            }
            std::thread::sleep(Duration::from_millis(100));
        }

        if !ready {
            let _ = child.kill();
            let _ = child.wait();
            return Err(AppError::BrainStart(
                "délai dépassé en attendant le démarrage du moteur local".into(),
            ));
        }

        self.child = Some(child);
        self.port = port;
        self.provider = spec.id.to_string();
        self.owner_token = Some(token);
        Ok(self.status())
    }

    pub fn stop(&mut self) {
        if let Some(mut child) = self.child.take() {
            let _ = child.kill();
            let _ = child.wait();
        }
        self.owner_token = None;
    }

    fn reap_if_exited(&mut self) {
        if let Some(child) = self.child.as_mut() {
            if matches!(child.try_wait(), Ok(Some(_))) {
                self.child = None;
                self.owner_token = None;
            }
        }
    }
}

impl Drop for BrainSupervisor {
    fn drop(&mut self) {
        self.stop();
    }
}

fn generate_owner_token() -> Result<Zeroizing<String>, AppError> {
    let mut bytes = [0u8; 32];
    getrandom::fill(&mut bytes).map_err(|_| AppError::EntropyUnavailable)?;
    let mut hex = String::with_capacity(64);
    for b in bytes {
        hex.push_str(&format!("{b:02x}"));
    }
    Ok(Zeroizing::new(hex))
}

fn pick_free_port(start: u16) -> u16 {
    for offset in 0..10u16 {
        let candidate = start.saturating_add(offset);
        if std::net::TcpListener::bind(("127.0.0.1", candidate)).is_ok() {
            return candidate;
        }
    }
    start
}

fn resolve_python_executable() -> Result<PathBuf, AppError> {
    if let Ok(explicit) = std::env::var("FREEFALL_PYTHON") {
        let p = PathBuf::from(explicit);
        if p.is_file() {
            return Ok(p);
        }
    }

    let mut roots: Vec<PathBuf> = Vec::new();
    if let Ok(cwd) = std::env::current_dir() {
        roots.extend(cwd.ancestors().take(7).map(PathBuf::from));
    }
    if let Ok(exe) = std::env::current_exe() {
        roots.extend(exe.ancestors().take(8).map(PathBuf::from));
    }

    for root in roots {
        for candidate in [
            root.join(".venv").join("Scripts").join("python.exe"),
            root.join("brain").join("python").join("python.exe"),
        ] {
            if candidate.is_file() {
                return Ok(candidate);
            }
        }
    }

    Ok(PathBuf::from("python"))
}
