import { Monitor } from "lucide-react";

interface ScreenConsentModalProps {
  providerLabel: string;
  isLocalProvider: boolean;
  privateApp: string;
  onAccept: () => void;
  onCancel: () => void;
  submitting: boolean;
}

export function ScreenConsentModal({
  providerLabel,
  isLocalProvider,
  privateApp,
  onAccept,
  onCancel,
  submitting,
}: ScreenConsentModalProps) {
  const scopeText = privateApp.trim()
    ? `uniquement les fenêtres de « ${privateApp.trim()} »`
    : "votre écran principal complet";

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="screen-consent-title">
      <div className="modal">
        <div className="brand">
          <Monitor size={18} color="var(--primary)" aria-hidden="true" />
          <strong id="screen-consent-title">Autoriser le partage d&apos;écran</strong>
        </div>
        <p className="muted" style={{ margin: 0 }}>
          Freefall s&apos;apprête à partager {scopeText} avec <strong>{providerLabel}</strong> le temps de cette tâche.
        </p>
        <ul className="muted" style={{ margin: 0, paddingLeft: 18 }}>
          <li>
            {isLocalProvider
              ? "Ce fournisseur s'exécute localement sur votre PC : aucune image n'est envoyée sur Internet."
              : "Les captures nécessaires à l'analyse visuelle seront transmises au fournisseur sélectionné."}
          </li>
          <li>Windows affiche une bordure jaune autour de la zone partagée et masque les gestionnaires de mots de passe.</li>
          <li>Appuyez deux fois sur <strong>Échap</strong> à tout moment pour arrêter immédiatement la session.</li>
        </ul>
        <div className="field-row" style={{ justifyContent: "flex-end" }}>
          <button type="button" className="btn" onClick={onCancel} disabled={submitting}>
            Annuler
          </button>
          <button type="button" className="btn btn-primary" onClick={onAccept} disabled={submitting}>
            {submitting ? "Validation..." : "Autoriser et lancer"}
          </button>
        </div>
      </div>
    </div>
  );
}
