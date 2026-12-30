//! Freefall for Windows — Tauri v2 companion backend.
//! Zero-trust frontend: API keys live strictly in Windows Credential Manager,
//! brain tokens stay in backend memory, and all execution runs through the native client.

mod brain;
mod credentials;
mod error;
mod runner;

use std::sync::Mutex;

use serde::Serialize;
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager, State};
use zeroize::Zeroizing;

use crate::brain::{BrainStatus, BrainSupervisor};
use crate::credentials::{ProviderStatus, delete_provider_key, list_provider_statuses, save_provider_key};
use crate::error::AppError;
use crate::runner::{TaskRequest, TaskRunner};

struct AppState {
    brain: Mutex<BrainSupervisor>,
    runner: Mutex<TaskRunner>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct BootstrapSnapshot {
    brain: BrainStatus,
    providers: Vec<ProviderStatus>,
    drive_consent_accepted: bool,
    screen_consented_providers: Vec<String>,
}

#[tauri::command]
fn get_bootstrap(state: State<'_, AppState>) -> Result<BootstrapSnapshot, AppError> {
    let brain_status = state
        .brain
        .lock()
        .map_err(|_| AppError::BrainStart("verrou interne indisponible".into()))?
        .status();
    let (consent, screen_consented_providers) = {
        let runner = state
            .runner
            .lock()
            .map_err(|_| AppError::Runner("verrou interne indisponible".into()))?;
        (
            runner.is_drive_consent_accepted(),
            runner.screen_consented_providers(),
        )
    };

    Ok(BootstrapSnapshot {
        brain: brain_status,
        providers: list_provider_statuses(),
        drive_consent_accepted: consent,
        screen_consented_providers,
    })
}

#[tauri::command]
fn save_api_key(provider_id: String, api_key: String) -> Result<Vec<ProviderStatus>, AppError> {
    save_provider_key(&provider_id, Zeroizing::new(api_key))?;
    Ok(list_provider_statuses())
}

#[tauri::command]
fn remove_api_key(provider_id: String) -> Result<Vec<ProviderStatus>, AppError> {
    delete_provider_key(&provider_id)?;
    Ok(list_provider_statuses())
}

#[tauri::command]
fn start_brain(provider_id: String, state: State<'_, AppState>) -> Result<BrainStatus, AppError> {
    let mut brain = state
        .brain
        .lock()
        .map_err(|_| AppError::BrainStart("verrou interne indisponible".into()))?;
    brain.start(&provider_id)
}

#[tauri::command]
fn stop_brain(state: State<'_, AppState>) -> Result<BrainStatus, AppError> {
    let mut brain = state
        .brain
        .lock()
        .map_err(|_| AppError::BrainStart("verrou interne indisponible".into()))?;
    brain.stop();
    Ok(brain.status())
}

#[tauri::command]
fn accept_drive_consent(accepted: bool, state: State<'_, AppState>) -> Result<bool, AppError> {
    let mut runner = state
        .runner
        .lock()
        .map_err(|_| AppError::Runner("verrou interne indisponible".into()))?;
    runner.set_drive_consent(accepted);
    Ok(runner.is_drive_consent_accepted())
}

#[tauri::command]
fn accept_screen_consent(
    provider_id: String,
    accepted: bool,
    state: State<'_, AppState>,
) -> Result<Vec<String>, AppError> {
    let mut runner = state
        .runner
        .lock()
        .map_err(|_| AppError::Runner("verrou interne indisponible".into()))?;
    runner.set_screen_consent(&provider_id, accepted)
}

#[tauri::command]
fn run_task(
    app: AppHandle,
    request: TaskRequest,
    state: State<'_, AppState>,
) -> Result<(), AppError> {
    let (port, provider_id, token) = {
        let mut brain = state
            .brain
            .lock()
            .map_err(|_| AppError::BrainNotRunning)?;
        let st = brain.status();
        if !st.running {
            return Err(AppError::BrainNotRunning);
        }
        (
            brain.port(),
            brain.provider().to_string(),
            brain.owner_token().map(str::to_string),
        )
    };

    let runner = state
        .runner
        .lock()
        .map_err(|_| AppError::Runner("verrou interne indisponible".into()))?;
    runner.launch(app, port, &provider_id, token.as_deref(), request)
}

#[tauri::command]
fn emergency_stop(state: State<'_, AppState>) -> Result<bool, AppError> {
    let runner = state
        .runner
        .lock()
        .map_err(|_| AppError::Runner("verrou interne indisponible".into()))?;
    Ok(runner.emergency_stop())
}

fn toggle_main_window(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let visible = window.is_visible().unwrap_or(false);
        if visible {
            let _ = window.hide();
        } else {
            let _ = window.show();
            let _ = window.set_focus();
        }
    }
}

pub fn run() {
    let builder = tauri::Builder::default()
        .manage(AppState {
            brain: Mutex::new(BrainSupervisor::new()),
            runner: Mutex::new(TaskRunner::new()),
        })
        .setup(|app| {
            let show_item = MenuItem::with_id(app, "show", "Ouvrir Freefall", true, None::<&str>)?;
            let stop_item = MenuItem::with_id(app, "stop", "Arrêt d'urgence (Stop)", true, None::<&str>)?;
            let quit_item = MenuItem::with_id(app, "quit", "Quitter Freefall", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&show_item, &stop_item, &quit_item])?;

            let mut tray = TrayIconBuilder::new()
                .menu(&menu)
                .tooltip("Freefall for Windows")
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "show" => toggle_main_window(app),
                    "stop" => {
                        if let Some(state) = app.try_state::<AppState>() {
                            if let Ok(runner) = state.runner.lock() {
                                let _ = runner.emergency_stop();
                            }
                        }
                    }
                    "quit" => {
                        if let Some(state) = app.try_state::<AppState>() {
                            if let Ok(runner) = state.runner.lock() {
                                let _ = runner.emergency_stop();
                            }
                            if let Ok(mut brain) = state.brain.lock() {
                                brain.stop();
                            }
                        }
                        app.exit(0);
                    }
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        toggle_main_window(tray.app_handle());
                    }
                });

            if let Some(icon) = app.default_window_icon() {
                tray = tray.icon(icon.clone());
            }
            let _ = tray.build(app)?;
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            get_bootstrap,
            save_api_key,
            remove_api_key,
            start_brain,
            stop_brain,
            accept_drive_consent,
            accept_screen_consent,
            run_task,
            emergency_stop,
        ]);

    if let Err(e) = builder.run(tauri::generate_context!()) {
        eprintln!("Freefall Windows companion failed to start: {e}");
    }
}
