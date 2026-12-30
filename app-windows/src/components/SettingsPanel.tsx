import { useState } from "react";
import { KeyRound, Trash2, CheckCircle2, ArrowLeft } from "lucide-react";
import type { ProviderStatus } from "../api/ipc";

interface SettingsPanelProps {
  providers: ProviderStatus[];
  selectedProvider: string;
  onSelectProvider: (id: string) => void;
  onSaveKey: (providerId: string, apiKey: string) => Promise<void>;
  onRemoveKey: (providerId: string) => Promise<void>;
  onClose: () => void;
}

export function SettingsPanel({
  providers,
  selectedProvider,
  onSelectProvider,
  onSaveKey,
  onRemoveKey,
  onClose,
}: SettingsPanelProps) {
  const [draftKey, setDraftKey] = useState("");
  const [busy, setBusy] = useState(false);

  const current = providers.find((p) => p.id === selectedProvider) ?? providers[0];

  async function handleSave(e: React.FormEvent) {
    e.preventDefault();
    if (!current || !draftKey.trim() || busy) return;
    setBusy(true);
    try {
      await onSaveKey(current.id, draftKey);
      // Immediately clear secret from component memory after IPC handoff.
      setDraftKey("");
    } finally {
      setBusy(false);
    }
  }

  async function handleDelete() {
    if (!current || busy) return;
    setBusy(true);
    try {
      await onRemoveKey(current.id);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-label="Réglages des modèles et clés API">
      <div className="field-row">
        <button type="button" className="btn" onClick={onClose} aria-label="Retour au panneau principal">
          <ArrowLeft size={14} aria-hidden="true" />
          Retour
        </button>
        <strong>Modèles &amp; Coffre Windows</strong>
      </div>

      <label className="muted" htmlFor="provider-select">
        Fournisseur IA actif
      </label>
      <select
        id="provider-select"
        className="input"
        value={selectedProvider}
        onChange={(e) => {
          onSelectProvider(e.target.value);
          setDraftKey("");
        }}
      >
        {providers.map((p) => (
          <option key={p.id} value={p.id}>
            {p.label} — {p.defaultModel}
          </option>
        ))}
      </select>

      {current && current.requiresKey ? (
        <form onSubmit={handleSave} style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <div className="field-row">
            <span className="muted">
              Clé <code>{current.envVar}</code>
            </span>
            {current.configured ? (
              <span className="status-pill online">
                <CheckCircle2 size={12} aria-hidden="true" />
                Enregistrée (Credential Manager)
              </span>
            ) : (
              <span className="status-pill">Non configurée</span>
            )}
          </div>

          <input
            type="password"
            className="input"
            autoComplete="off"
            spellCheck={false}
            placeholder="Coller la clé API (jamais affichée ni stockée en clair)"
            value={draftKey}
            onChange={(e) => setDraftKey(e.target.value)}
            disabled={busy}
          />

          <div className="field-row">
            <button type="submit" className="btn btn-primary" disabled={busy || !draftKey.trim()}>
              <KeyRound size={14} aria-hidden="true" />
              {busy ? "Enregistrement sécurisé..." : "Enregistrer dans Windows"}
            </button>
            {current.configured && (
              <button
                type="button"
                className="btn btn-danger"
                onClick={handleDelete}
                disabled={busy}
                aria-label="Supprimer la clé enregistrée"
              >
                <Trash2 size={14} aria-hidden="true" />
                Supprimer
              </button>
            )}
          </div>
        </form>
      ) : (
        <p className="muted" style={{ margin: 0 }}>
          Ce mode fonctionne localement sans clé API externe. Aucune donnée ne quitte votre PC.
        </p>
      )}
    </section>
  );
}
