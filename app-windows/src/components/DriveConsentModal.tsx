import { ShieldAlert } from "lucide-react";

interface DriveConsentModalProps {
  onAccept: () => void;
  onCancel: () => void;
  submitting: boolean;
}

export function DriveConsentModal({ onAccept, onCancel, submitting }: DriveConsentModalProps) {
  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="drive-consent-title">
      <div className="modal">
        <div className="brand">
          <ShieldAlert size={18} color="var(--warning)" aria-hidden="true" />
          <strong id="drive-consent-title">Activer le mode Drive sur Windows</strong>
        </div>
        <p className="muted" style={{ margin: 0 }}>
          En mode Drive, Freefall capture votre écran (hors gestionnaires de mots de passe masqués)
          et peut déplacer le curseur, cliquer et saisir du texte dans vos fenêtres.
        </p>
        <ul className="muted" style={{ margin: 0, paddingLeft: 18 }}>
          <li>Appuyez deux fois sur <strong>Échap</strong> à tout moment pour tout arrêter immédiatement.</li>
          <li>Tout mouvement de souris ou touche clavier met l&apos;agent en pause.</li>
          <li>Les fenêtres lancées en administrateur (UAC) ne transmettent pas Échap à un processus standard.</li>
        </ul>
        <div className="field-row" style={{ justifyContent: "flex-end" }}>
          <button type="button" className="btn" onClick={onCancel} disabled={submitting}>
            Annuler
          </button>
          <button type="button" className="btn btn-primary" onClick={onAccept} disabled={submitting}>
            {submitting ? "Validation..." : "J'ai compris, autoriser Drive"}
          </button>
        </div>
      </div>
    </div>
  );
}
