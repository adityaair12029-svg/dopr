//! Typed backend errors for the Freefall Windows companion.
//! User-facing messages never expose raw filesystem paths, error codes, keys, or stack traces.

use serde::Serialize;
use thiserror::Error;

#[derive(Debug, Error)]
pub enum AppError {
    #[error("Le fournisseur IA sélectionné ({0}) n'est pas reconnu. Choisissez un fournisseur dans les réglages.")]
    InvalidProvider(String),

    #[error("La clé saisie est vide ou mal formée. Vos clés existantes sont intactes ; collez une clé valide puis réessayez.")]
    InvalidSecret,

    #[error("Le coffre d'identifiants Windows est temporairement inaccessible. Vos données sont intactes ; fermez puis rouvrez l'application.")]
    CredentialStore,

    #[error("Le moteur local Freefall est arrêté. Cliquez sur Démarrer ou lancez directement votre instruction.")]
    BrainNotRunning,

    #[error("Le moteur local Freefall n'a pas pu démarrer : {0}")]
    BrainStart(String),

    #[error("L'action n'a pas pu démarrer : {0}")]
    Runner(String),

    #[error("Votre accord est requis avant d'autoriser le contrôle du curseur et du clavier en mode Drive.")]
    ConsentRequired,

    #[error("Votre accord est requis avant de partager votre écran avec {0}.")]
    ScreenConsentRequired(String),

    #[error("Le générateur aléatoire sécurisé de Windows est indisponible. Redémarrez votre session Windows puis réessayez.")]
    EntropyUnavailable,
}

impl Serialize for AppError {
    fn serialize<S>(&self, serializer: S) -> Result<S::Ok, S::Error>
    where
        S: serde::Serializer,
    {
        serializer.serialize_str(&self.to_string())
    }
}
