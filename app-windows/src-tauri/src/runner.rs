//! Task runner invoking the verified `freefall-windows` native Rust binary.
//! Enforces interactive screen-sharing and Drive consent and supports instant Emergency Stop.

use std::collections::BTreeSet;
use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Emitter};

use crate::credentials::find_provider;
use crate::error::AppError;

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct TaskRequest {
    pub prompt: String,
    pub mode: String,
    pub private_app: Option<String>,
    pub use_fake_screen: bool,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct TaskLogEvent {
    pub stream: String,
    pub line: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct TaskFinishedEvent {
    pub ok: bool,
    pub exit_code: i32,
}

pub struct TaskRunner {
    active: Arc<Mutex<Option<Child>>>,
    drive_consent_accepted: bool,
    screen_consented_providers: BTreeSet<String>,
}

impl TaskRunner {
    pub fn new() -> Self {
        Self {
            active: Arc::new(Mutex::new(None)),
            drive_consent_accepted: false,
            screen_consented_providers: BTreeSet::new(),
        }
    }

    pub fn is_drive_consent_accepted(&self) -> bool {
        self.drive_consent_accepted
    }

    pub fn set_drive_consent(&mut self, accepted: bool) {
        self.drive_consent_accepted = accepted;
    }

    pub fn screen_consented_providers(&self) -> Vec<String> {
        self.screen_consented_providers.iter().cloned().collect()
    }

    pub fn has_screen_consent(&self, provider_id: &str) -> bool {
        self.screen_consented_providers.contains(provider_id)
    }

    pub fn set_screen_consent(&mut self, provider_id: &str, accepted: bool) -> Result<Vec<String>, AppError> {
        let spec = find_provider(provider_id)?;
        if accepted {
            self.screen_consented_providers.insert(spec.id.to_string());
        } else {
            self.screen_consented_providers.remove(spec.id);
        }
        Ok(self.screen_consented_providers())
    }

    pub fn emergency_stop(&self) -> bool {
        if let Ok(mut guard) = self.active.lock() {
            if let Some(mut child) = guard.take() {
                let _ = child.kill();
                let _ = child.wait();
                return true;
            }
        }
        false
    }

    pub fn launch(
        &self,
        app: AppHandle,
        port: u16,
        provider_id: &str,
        owner_token: Option<&str>,
        req: TaskRequest,
    ) -> Result<(), AppError> {
        let prompt = req.prompt.trim().to_string();
        if prompt.is_empty() || prompt.len() > 2000 {
            return Err(AppError::Runner(
                "Votre instruction est vide ou dépasse la limite autorisée (2000 caractères).".into(),
            ));
        }

        let mode = match req.mode.as_str() {
            "dry-run" | "guide" | "background" | "drive" => req.mode.as_str(),
            _ => return Err(AppError::Runner("Le mode d'exécution choisi n'est pas reconnu.".into())),
        };

        let private_app = req
            .private_app
            .as_deref()
            .map(str::trim)
            .filter(|s| !s.is_empty());

        if mode == "background" && private_app.is_none() {
            return Err(AppError::Runner(
                "Le mode Fond agit sur une seule application : indiquez son nom dans « Application ciblée » (ex. notepad).".into(),
            ));
        }

        let provider_spec = find_provider(provider_id)?;
        if !req.use_fake_screen && !self.has_screen_consent(provider_spec.id) {
            return Err(AppError::ScreenConsentRequired(provider_spec.label.to_string()));
        }

        if mode == "drive" && !self.drive_consent_accepted {
            return Err(AppError::ConsentRequired);
        }

        // Stop any previous active task before launching a new one.
        let _ = self.emergency_stop();

        let brain_url = format!("ws://127.0.0.1:{port}/v1/session");
        let client_exe = resolve_client_executable()?;
        let mut cmd = Command::new(&client_exe);
        cmd.args([
            "--brain",
            &brain_url,
            "--mode",
            mode,
            "--text",
            &prompt,
        ]);

        if req.use_fake_screen {
            cmd.arg("--fake");
        } else {
            // Validated above against explicit interactive UI screen-sharing consent.
            cmd.arg("--yes");
        }

        if mode == "drive" && self.drive_consent_accepted {
            cmd.arg("--drive-consented");
        }

        if let Some(app_name) = private_app {
            cmd.args(["--private", app_name]);
        }

        if let Some(token) = owner_token {
            cmd.env("FREEFALL_OWNER_TOKEN", token);
            cmd.env("FREEFALL_OWNER_BRAIN", &brain_url);
        }

        cmd.stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());

        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            cmd.creation_flags(CREATE_NO_WINDOW);
        }

        let mut child = cmd.spawn().map_err(|_| {
            AppError::Runner(
                "Le composant natif Windows de Freefall est introuvable. Vérifiez que la compilation est terminée.".into(),
            )
        })?;

        let stdout = child.stdout.take();
        let stderr = child.stderr.take();

        if let Ok(mut guard) = self.active.lock() {
            *guard = Some(child);
        }

        if let Some(out) = stdout {
            let app_out = app.clone();
            std::thread::spawn(move || {
                for line in BufReader::new(out).lines().map_while(Result::ok) {
                    let _ = app_out.emit(
                        "task-log",
                        TaskLogEvent {
                            stream: "stdout".into(),
                            line,
                        },
                    );
                }
            });
        }

        if let Some(err) = stderr {
            let app_err = app.clone();
            std::thread::spawn(move || {
                for line in BufReader::new(err).lines().map_while(Result::ok) {
                    let _ = app_err.emit(
                        "task-log",
                        TaskLogEvent {
                            stream: "stderr".into(),
                            line,
                        },
                    );
                }
            });
        }

        let active_ref = Arc::clone(&self.active);
        std::thread::spawn(move || {
            let exit_code = loop {
                std::thread::sleep(Duration::from_millis(80));
                let status = if let Ok(mut guard) = active_ref.lock() {
                    if let Some(child) = guard.as_mut() {
                        match child.try_wait() {
                            Ok(Some(s)) => {
                                *guard = None;
                                Some(s.code().unwrap_or(1))
                            }
                            Ok(None) => None,
                            Err(_) => {
                                *guard = None;
                                Some(1)
                            }
                        }
                    } else {
                        Some(0)
                    }
                } else {
                    Some(1)
                };
                if let Some(code) = status {
                    break code;
                }
            };
            let _ = app.emit(
                "task-finished",
                TaskFinishedEvent {
                    ok: exit_code == 0,
                    exit_code,
                },
            );
        });

        Ok(())
    }
}

fn resolve_client_executable() -> Result<PathBuf, AppError> {
    if let Ok(explicit) = std::env::var("FREEFALL_CLIENT_EXE") {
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
            root.join("freefall-windows.exe"),
            root.join("bin").join("freefall-windows.exe"),
            root.join("clients").join("target").join("release").join("freefall-windows.exe"),
            root.join("clients").join("target").join("debug").join("freefall-windows.exe"),
        ] {
            if candidate.is_file() {
                return Ok(candidate);
            }
        }
    }

    Ok(PathBuf::from("freefall-windows.exe"))
}
