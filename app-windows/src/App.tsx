import { useCallback, useEffect, useState } from "react";
import { Lock, Play, Power, Settings, Square, Terminal } from "lucide-react";
import {
  acceptDriveConsent,
  acceptScreenConsent,
  emergencyStop,
  getBootstrap,
  onTaskFinished,
  onTaskLog,
  removeApiKey,
  runTask,
  saveApiKey,
  startBrain,
  stopBrain,
  type BootstrapSnapshot,
  type ExecutionMode,
  type TaskLogEvent,
} from "./api/ipc";
import { DriveConsentModal } from "./components/DriveConsentModal";
import { ScreenConsentModal } from "./components/ScreenConsentModal";
import { SettingsPanel } from "./components/SettingsPanel";

const MODES: { id: ExecutionMode; label: string }[] = [
  { id: "dry-run", label: "Dry-Run" },
  { id: "guide", label: "Guide" },
  { id: "background", label: "Fond" },
  { id: "drive", label: "Drive" },
];

export function App() {
  const [snapshot, setSnapshot] = useState<BootstrapSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [showConsentModal, setShowConsentModal] = useState(false);
  const [showScreenConsentModal, setShowScreenConsentModal] = useState(false);
  const [selectedProvider, setSelectedProvider] = useState("demo");
  const [mode, setMode] = useState<ExecutionMode>("dry-run");
  const [privateApp, setPrivateApp] = useState("");
  const [useFakeScreen, setUseFakeScreen] = useState(false);
  const [prompt, setPrompt] = useState("");
  const [brainBusy, setBrainBusy] = useState(false);
  const [running, setRunning] = useState(false);
  const [consentBusy, setConsentBusy] = useState(false);
  const [logs, setLogs] = useState<TaskLogEvent[]>([]);

  const loadBootstrap = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await getBootstrap();
      setSnapshot(data);
      setSelectedProvider(data.brain.provider || "demo");
    } catch {
      setError("Impossible d'initialiser le moteur local Freefall. Vérifiez l'installation puis réessayez.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadBootstrap();
  }, [loadBootstrap]);

  useEffect(() => {
    let active = true;
    const unlisteners: Array<() => void> = [];
    void Promise.all([
      onTaskLog((evt) => {
        if (active) setLogs((prev) => [...prev.slice(-199), evt]);
      }),
      onTaskFinished((evt) => {
        if (active) {
          setRunning(false);
          setLogs((prev) => [
            ...prev,
            {
              stream: evt.ok ? "stdout" : "stderr",
              line: evt.ok ? "Tâche terminée." : "La tâche s'est arrêtée avant la fin.",
            },
          ]);
        }
      }),
    ]).then((fns) => {
      if (!active) {
        fns.forEach((u) => u());
      } else {
        unlisteners.push(...fns);
      }
    });

    return () => {
      active = false;
      unlisteners.forEach((u) => u());
    };
  }, []);

  async function handleToggleBrain() {
    if (!snapshot || brainBusy) return;
    setBrainBusy(true);
    setError(null);
    try {
      const brain = snapshot.brain.running
        ? await stopBrain()
        : await startBrain(selectedProvider);
      setSnapshot({ ...snapshot, brain });
    } catch (e) {
      setError(typeof e === "string" ? e : "Le moteur Freefall n'a pas pu changer d'état.");
    } finally {
      setBrainBusy(false);
    }
  }

  function handleSelectMode(nextMode: ExecutionMode) {
    if (nextMode === "drive" && snapshot && !snapshot.driveConsentAccepted) {
      setShowConsentModal(true);
      return;
    }
    setMode(nextMode);
  }

  async function handleAcceptConsent() {
    if (!snapshot || consentBusy) return;
    setConsentBusy(true);
    try {
      const accepted = await acceptDriveConsent(true);
      setSnapshot({ ...snapshot, driveConsentAccepted: accepted });
      setShowConsentModal(false);
      if (accepted) setMode("drive");
    } catch {
      setError("Impossible d'enregistrer votre consentement. Réessayez.");
    } finally {
      setConsentBusy(false);
    }
  }

  async function executeCurrentTask(currentSnapshot: BootstrapSnapshot) {
    setError(null);
    setLogs([]);
    setRunning(true);
    try {
      let activeBrain = currentSnapshot.brain;
      if (!activeBrain.running || activeBrain.provider !== selectedProvider) {
        activeBrain = await startBrain(selectedProvider);
        setSnapshot((prev) => (prev ? { ...prev, brain: activeBrain } : prev));
      }
      await runTask({
        prompt: prompt.trim(),
        mode,
        privateApp: privateApp.trim() || null,
        useFakeScreen,
      });
    } catch (err) {
      setRunning(false);
      setError(typeof err === "string" ? err : "Impossible de lancer la tâche demandée.");
    }
  }

  async function handleRun(e: React.FormEvent) {
    e.preventDefault();
    if (!snapshot || running || !prompt.trim()) return;

    if (mode === "background" && !privateApp.trim()) {
      setError("Le mode Fond agit sur une seule application : indiquez son nom dans « Application ciblée » (ex. notepad).");
      return;
    }

    if (mode === "drive" && !snapshot.driveConsentAccepted) {
      setShowConsentModal(true);
      return;
    }

    if (!useFakeScreen && !snapshot.screenConsentedProviders.includes(selectedProvider)) {
      setShowScreenConsentModal(true);
      return;
    }

    await executeCurrentTask(snapshot);
  }

  async function handleAcceptScreenConsent() {
    if (!snapshot || consentBusy) return;
    setConsentBusy(true);
    try {
      const screenConsentedProviders = await acceptScreenConsent(selectedProvider, true);
      const updated: BootstrapSnapshot = { ...snapshot, screenConsentedProviders };
      setSnapshot(updated);
      setShowScreenConsentModal(false);
      await executeCurrentTask(updated);
    } catch {
      setError("Impossible d'enregistrer votre accord de partage d'écran. Réessayez.");
    } finally {
      setConsentBusy(false);
    }
  }

  async function handleStop() {
    try {
      await emergencyStop();
    } finally {
      setRunning(false);
    }
  }

  async function handleSaveKey(providerId: string, apiKey: string) {
    setError(null);
    try {
      const providers = await saveApiKey(providerId, apiKey);
      setSnapshot((prev) => (prev ? { ...prev, providers } : prev));
    } catch (e) {
      setError(typeof e === "string" ? e : "Échec d'enregistrement dans le coffre Windows.");
    }
  }

  async function handleRemoveKey(providerId: string) {
    setError(null);
    try {
      const providers = await removeApiKey(providerId);
      setSnapshot((prev) => (prev ? { ...prev, providers } : prev));
    } catch (e) {
      setError(typeof e === "string" ? e : "Échec de suppression dans le coffre Windows.");
    }
  }

  const activeProviderInfo = snapshot?.providers.find((p) => p.id === selectedProvider);
  const backgroundNeedsTarget = mode === "background" && !privateApp.trim();

  return (
    <main className="app-shell">
      <header className="header">
        <div className="brand">
          <span className="brand-title">Freefall</span>
          <span className={`status-pill ${snapshot?.brain.running ? "online" : ""}`}>
            <span className="status-dot" aria-hidden="true" />
            {snapshot?.brain.running
              ? `127.0.0.1:${snapshot.brain.port} (${snapshot.brain.provider})`
              : "Moteur arrêté"}
          </span>
        </div>

        <div className="brand">
          <button
            type="button"
            className="icon-btn"
            onClick={handleToggleBrain}
            disabled={brainBusy || loading}
            aria-label={snapshot?.brain.running ? "Arrêter le moteur Freefall" : "Démarrer le moteur Freefall"}
            title={snapshot?.brain.running ? "Arrêter le moteur" : "Démarrer le moteur"}
          >
            <Power size={15} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="icon-btn"
            onClick={() => setShowSettings((s) => !s)}
            aria-label="Ouvrir les réglages et clés API"
            title="Réglages"
          >
            <Settings size={15} aria-hidden="true" />
          </button>
        </div>
      </header>

      {error && (
        <div className="banner-error" role="alert">
          <span>{error}</span>
          <button type="button" className="btn" onClick={() => setError(null)}>
            Fermer
          </button>
        </div>
      )}

      {loading ? (
        <section className="card" aria-busy="true" aria-label="Chargement de Freefall">
          <div className="skeleton" style={{ width: "60%" }} />
          <div className="skeleton" style={{ width: "100%", height: 56 }} />
          <div className="skeleton" style={{ width: "40%" }} />
        </section>
      ) : showSettings && snapshot ? (
        <SettingsPanel
          providers={snapshot.providers}
          selectedProvider={selectedProvider}
          onSelectProvider={setSelectedProvider}
          onSaveKey={handleSaveKey}
          onRemoveKey={handleRemoveKey}
          onClose={() => setShowSettings(false)}
        />
      ) : (
        <>
          <form className="card" onSubmit={handleRun}>
            <div className="segmented" role="tablist" aria-label="Mode d'exécution">
              {MODES.map((m) => (
                <button
                  key={m.id}
                  type="button"
                  role="tab"
                  aria-selected={mode === m.id}
                  className={`seg-btn ${mode === m.id ? "active" : ""}`}
                  onClick={() => handleSelectMode(m.id)}
                >
                  {m.id === "drive" && !snapshot?.driveConsentAccepted && (
                    <Lock size={11} aria-hidden="true" />
                  )}
                  {m.label}
                </button>
              ))}
            </div>

            <textarea
              className="textarea"
              placeholder="Décrivez ce que Freefall doit faire (ex. : ouvrir Calculatrice)..."
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              disabled={running}
              aria-label="Instruction pour Freefall"
            />

            <div className="field-row">
              <input
                type="text"
                className="input"
                placeholder={
                  mode === "background"
                    ? "Application ciblée requise (ex. notepad)"
                    : "Application ciblée (optionnel, ex. notepad)"
                }
                value={privateApp}
                onChange={(e) => setPrivateApp(e.target.value)}
                disabled={running}
                aria-required={mode === "background"}
                aria-label="Restreindre à une seule application Windows"
              />
              <label className="muted" style={{ display: "inline-flex", alignItems: "center", gap: 6, whiteSpace: "nowrap" }}>
                <input
                  type="checkbox"
                  checked={useFakeScreen}
                  onChange={(e) => setUseFakeScreen(e.target.checked)}
                  disabled={running}
                />
                Écran simulé
              </label>
            </div>

            <div className="field-row">
              <button
                type="submit"
                className="btn btn-primary"
                disabled={running || !prompt.trim() || backgroundNeedsTarget}
              >
                <Play size={14} aria-hidden="true" />
                {running ? "Exécution sécurisée..." : "Exécuter"}
              </button>
              <button
                type="button"
                className="btn btn-danger"
                onClick={handleStop}
                disabled={!running}
                aria-label="Arrêt d'urgence immédiat"
              >
                <Square size={13} aria-hidden="true" />
                Stop (Échap ×2)
              </button>
            </div>
          </form>

          <section className="log-panel" aria-label="Journal d'exécution" aria-live="polite">
            {logs.length === 0 ? (
              <div className="empty-state">
                <Terminal size={20} aria-hidden="true" />
                <div>Aucune tâche exécutée pour le moment.</div>
                <button
                  type="button"
                  className="btn"
                  onClick={() => {
                    setUseFakeScreen(true);
                    setMode("dry-run");
                    setPrompt("hi");
                  }}
                >
                  Préparer une démo hors-ligne
                </button>
              </div>
            ) : (
              logs.map((entry, idx) => (
                <div key={idx} className={`log-line ${entry.stream}`}>
                  {entry.line}
                </div>
              ))
            )}
          </section>
        </>
      )}

      {showConsentModal && (
        <DriveConsentModal
          onAccept={() => void handleAcceptConsent()}
          onCancel={() => setShowConsentModal(false)}
          submitting={consentBusy}
        />
      )}

      {showScreenConsentModal && (
        <ScreenConsentModal
          providerLabel={activeProviderInfo?.label ?? selectedProvider}
          isLocalProvider={!activeProviderInfo?.requiresKey}
          privateApp={privateApp}
          onAccept={() => void handleAcceptScreenConsent()}
          onCancel={() => setShowScreenConsentModal(false)}
          submitting={consentBusy}
        />
      )}
    </main>
  );
}
