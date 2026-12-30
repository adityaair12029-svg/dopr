//! Secure API key storage backed by Windows Credential Manager.
//! Secrets are zeroized from RAM on drop and NEVER returned over IPC to the frontend.

use serde::Serialize;
use zeroize::Zeroizing;

use crate::error::AppError;

/// Supported AI provider descriptors.
#[derive(Debug, Clone, Copy)]
pub struct ProviderSpec {
    pub id: &'static str,
    pub label: &'static str,
    pub env_var: &'static str,
    pub default_model: &'static str,
}

pub const PROVIDERS: &[ProviderSpec] = &[
    ProviderSpec {
        id: "openrouter",
        label: "OpenRouter",
        env_var: "OPENROUTER_API_KEY",
        default_model: "openrouter:openai/gpt-6.1-terra",
    },
    ProviderSpec {
        id: "openai",
        label: "OpenAI",
        env_var: "OPENAI_API_KEY",
        default_model: "openai:gpt-6.1-terra",
    },
    ProviderSpec {
        id: "anthropic",
        label: "Anthropic",
        env_var: "ANTHROPIC_API_KEY",
        default_model: "anthropic:claude-fable-5.2",
    },
    ProviderSpec {
        id: "gemini",
        label: "Google Gemini",
        env_var: "GEMINI_API_KEY",
        default_model: "gemini:gemini-3.5-flash-lite",
    },
    ProviderSpec {
        id: "ollama",
        label: "Ollama (Local)",
        env_var: "",
        default_model: "ollama:qwen2.5vl:7b",
    },
    ProviderSpec {
        id: "demo",
        label: "Demo (Hors-ligne)",
        env_var: "",
        default_model: "fake:demo",
    },
];

/// Non-sensitive provider status sent to the frontend (never includes secret values).
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ProviderStatus {
    pub id: String,
    pub label: String,
    pub env_var: String,
    pub default_model: String,
    pub requires_key: bool,
    pub configured: bool,
}

pub fn find_provider(id: &str) -> Result<&'static ProviderSpec, AppError> {
    PROVIDERS
        .iter()
        .find(|p| p.id == id)
        .ok_or_else(|| AppError::InvalidProvider(id.to_string()))
}

fn target_name(env_var: &str) -> String {
    format!("Freefall:api_key:{env_var}")
}

/// Returns status of every supported provider without exposing any key value.
pub fn list_provider_statuses() -> Vec<ProviderStatus> {
    PROVIDERS
        .iter()
        .map(|p| {
            let requires_key = !p.env_var.is_empty();
            let configured = if requires_key {
                read_secret(p.env_var).ok().flatten().is_some()
                    || std::env::var(p.env_var).ok().is_some_and(|v| !v.trim().is_empty())
            } else {
                true
            };
            ProviderStatus {
                id: p.id.to_string(),
                label: p.label.to_string(),
                env_var: p.env_var.to_string(),
                default_model: p.default_model.to_string(),
                requires_key,
                configured,
            }
        })
        .collect()
}

/// Collects all configured provider keys into zeroizing memory for child-process env injection only.
pub fn collect_brain_env_keys() -> Vec<(String, Zeroizing<String>)> {
    let mut out = Vec::new();
    for p in PROVIDERS {
        if p.env_var.is_empty() {
            continue;
        }
        if let Ok(Some(secret)) = read_secret(p.env_var) {
            out.push((p.env_var.to_string(), secret));
        }
    }
    out
}

pub fn save_provider_key(provider_id: &str, raw_key: Zeroizing<String>) -> Result<(), AppError> {
    let spec = find_provider(provider_id)?;
    if spec.env_var.is_empty() {
        return Ok(());
    }
    let trimmed = Zeroizing::new(raw_key.trim().to_string());
    if trimmed.is_empty() || trimmed.len() > 512 || trimmed.contains(['\r', '\n', '\0']) {
        return Err(AppError::InvalidSecret);
    }
    write_secret(spec.env_var, &trimmed)
}

pub fn delete_provider_key(provider_id: &str) -> Result<(), AppError> {
    let spec = find_provider(provider_id)?;
    if spec.env_var.is_empty() {
        return Ok(());
    }
    remove_secret(spec.env_var)
}

#[cfg(windows)]
fn to_wide_null(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}

#[cfg(windows)]
fn write_secret(env_var: &str, secret: &Zeroizing<String>) -> Result<(), AppError> {
    use windows::Win32::Security::Credentials::{
        CRED_PERSIST_LOCAL_MACHINE, CRED_TYPE_GENERIC, CREDENTIALW, CredWriteW,
    };
    use windows::core::PWSTR;

    let target = to_wide_null(&target_name(env_var));
    let user = to_wide_null(env_var);
    let mut bytes = Zeroizing::new(secret.as_bytes().to_vec());
    let blob_len = u32::try_from(bytes.len()).map_err(|_| AppError::InvalidSecret)?;

    let cred = CREDENTIALW {
        Type: CRED_TYPE_GENERIC,
        TargetName: PWSTR(target.as_ptr() as *mut u16),
        UserName: PWSTR(user.as_ptr() as *mut u16),
        CredentialBlobSize: blob_len,
        CredentialBlob: bytes.as_mut_ptr(),
        Persist: CRED_PERSIST_LOCAL_MACHINE,
        ..Default::default()
    };

    // SAFETY: `target`, `user`, and `bytes` remain alive and valid for the duration of `CredWriteW`.
    unsafe { CredWriteW(&cred, 0) }.map_err(|_| AppError::CredentialStore)?;
    Ok(())
}

#[cfg(windows)]
fn read_secret(env_var: &str) -> Result<Option<Zeroizing<String>>, AppError> {
    use windows::Win32::Foundation::ERROR_NOT_FOUND;
    use windows::Win32::Security::Credentials::{
        CRED_TYPE_GENERIC, CREDENTIALW, CredFree, CredReadW,
    };
    use windows::core::PCWSTR;

    let target = to_wide_null(&target_name(env_var));
    let mut cred_ptr: *mut CREDENTIALW = std::ptr::null_mut();

    // SAFETY: `target` is null-terminated UTF-16 and `cred_ptr` is freed via `CredFree` on success.
    let res = unsafe { CredReadW(PCWSTR(target.as_ptr()), CRED_TYPE_GENERIC, Some(0), &mut cred_ptr) };
    if let Err(e) = res {
        if e.code() == ERROR_NOT_FOUND.to_hresult() {
            return Ok(None);
        }
        return Err(AppError::CredentialStore);
    }
    if cred_ptr.is_null() {
        return Ok(None);
    }

    let secret = unsafe {
        let cred = &*cred_ptr;
        let len = cred.CredentialBlobSize as usize;
        let out = if len > 0 && !cred.CredentialBlob.is_null() {
            let slice = std::slice::from_raw_parts(cred.CredentialBlob, len);
            std::str::from_utf8(slice).ok().map(|s| Zeroizing::new(s.to_string()))
        } else {
            None
        };
        CredFree(cred_ptr.cast());
        out
    };
    Ok(secret)
}

#[cfg(windows)]
fn remove_secret(env_var: &str) -> Result<(), AppError> {
    use windows::Win32::Foundation::ERROR_NOT_FOUND;
    use windows::Win32::Security::Credentials::{CRED_TYPE_GENERIC, CredDeleteW};
    use windows::core::PCWSTR;

    let target = to_wide_null(&target_name(env_var));
    // SAFETY: `target` is a valid null-terminated UTF-16 buffer.
    let res = unsafe { CredDeleteW(PCWSTR(target.as_ptr()), CRED_TYPE_GENERIC, Some(0)) };
    if let Err(e) = res {
        if e.code() != ERROR_NOT_FOUND.to_hresult() {
            return Err(AppError::CredentialStore);
        }
    }
    Ok(())
}

#[cfg(not(windows))]
fn write_secret(_env_var: &str, _secret: &Zeroizing<String>) -> Result<(), AppError> {
    Err(AppError::CredentialStore)
}

#[cfg(not(windows))]
fn read_secret(_env_var: &str) -> Result<Option<Zeroizing<String>>, AppError> {
    Ok(None)
}

#[cfg(not(windows))]
fn remove_secret(_env_var: &str) -> Result<(), AppError> {
    Ok(())
}
