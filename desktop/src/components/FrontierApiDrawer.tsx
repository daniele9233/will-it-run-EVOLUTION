/** Inline Frontier API Key Vault Drawer for Prism Benchmarks:
 *  Allows entering, testing, and removing API keys for Anthropic Claude, OpenAI ChatGPT,
 *  DeepSeek, and Google Gemini (DPAPI encrypted, 0 local VRAM), plus adding custom model IDs.
 */

import { Check, Eye, EyeOff, KeyRound, Plus, ShieldCheck, Trash2, X } from "lucide-react";
import { useId, useState, type FormEvent } from "react";

import {
  addCustomCloudModel,
  deleteCloudKey,
  deleteCustomCloudModel,
  saveCloudKey,
  testCloudKey,
  type CloudProviderId,
  type CloudProviderStatus,
} from "../lib/core";

const PROVIDER_HINTS: Record<CloudProviderId, { placeholder: string; keyFormat: string; customExample: string }> = {
  claude: {
    placeholder: "sk-ant-api03-…",
    keyFormat: "Anthropic Console (inizia con sk-ant-)",
    customExample: "claude-opus-4-6",
  },
  openai: {
    placeholder: "sk-proj-…",
    keyFormat: "OpenAI Platform (inizia con sk-)",
    customExample: "gpt-5.4",
  },
  deepseek: {
    placeholder: "sk-…",
    keyFormat: "DeepSeek API Platform (inizia con sk-)",
    customExample: "deepseek-reasoner",
  },
  gemini: {
    placeholder: "AIza…",
    keyFormat: "Google AI Studio (API key Gemini)",
    customExample: "gemini-2.5-pro",
  },
};

export function FrontierApiDrawer({
  providers,
  onChanged,
  onClose,
}: {
  providers: CloudProviderStatus[];
  onChanged: () => Promise<void>;
  onClose: () => void;
}) {
  const baseId = useId();
  const [draftKeys, setDraftKeys] = useState<Record<string, string>>({});
  const [revealed, setRevealed] = useState<Record<string, boolean>>({});
  const [busyProvider, setBusyProvider] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<Record<string, { ok: boolean; text: string }>>({});
  const [customModelDraft, setCustomModelDraft] = useState<Record<string, { id: string; label: string; vision: boolean }>>({});

  async function handleSave(e: FormEvent<HTMLFormElement>, pid: CloudProviderId) {
    e.preventDefault();
    const val = (draftKeys[pid] || "").trim();
    if (val.length < 8) {
      setFeedback(prev => ({
        ...prev,
        [pid]: { ok: false, text: "Inserisci una API key valida (almeno 8 caratteri)." },
      }));
      return;
    }
    setBusyProvider(pid);
    setFeedback(prev => ({ ...prev, [pid]: { ok: true, text: "Salvataggio cifrato in corso…" } }));
    try {
      const res = await saveCloudKey(pid, val);
      setDraftKeys(prev => ({ ...prev, [pid]: "" }));
      setRevealed(prev => ({ ...prev, [pid]: false }));
      setFeedback(prev => ({
        ...prev,
        [pid]: { ok: true, text: `Chiave salvata (${res.hint}) · ora puoi testare i modelli di questo provider.` },
      }));
      await onChanged();
    } catch (err) {
      setFeedback(prev => ({ ...prev, [pid]: { ok: false, text: `Errore salvataggio: ${String(err)}` } }));
    } finally {
      setBusyProvider(null);
    }
  }

  async function handleTest(pid: CloudProviderId) {
    setBusyProvider(pid);
    setFeedback(prev => ({ ...prev, [pid]: { ok: true, text: "Ping API live in corso…" } }));
    try {
      const res = await testCloudKey(pid);
      setFeedback(prev => ({
        ...prev,
        [pid]: res.ok
          ? { ok: true, text: "Connessione verificata: API key attiva e funzionante." }
          : { ok: false, text: `Verifica fallita: ${res.error || `HTTP ${res.status ?? "errore"}`}` },
      }));
    } catch (err) {
      setFeedback(prev => ({ ...prev, [pid]: { ok: false, text: `Errore test: ${String(err)}` } }));
    } finally {
      setBusyProvider(null);
    }
  }

  async function handleDelete(pid: CloudProviderId) {
    setBusyProvider(pid);
    try {
      await deleteCloudKey(pid);
      setFeedback(prev => ({ ...prev, [pid]: { ok: true, text: "API key rimossa dal vault." } }));
      await onChanged();
    } catch (err) {
      setFeedback(prev => ({ ...prev, [pid]: { ok: false, text: `Errore rimozione: ${String(err)}` } }));
    } finally {
      setBusyProvider(null);
    }
  }

  async function handleAddCustomModel(e: FormEvent<HTMLFormElement>, pid: CloudProviderId) {
    e.preventDefault();
    const draft = customModelDraft[pid] ?? { id: "", label: "", vision: true };
    const cleanId = draft.id.trim();
    if (cleanId.length < 2) {
      setFeedback(prev => ({
        ...prev,
        [pid]: { ok: false, text: "Inserisci l'ID esatto del modello (es. claude-opus-4-6 o gpt-5.4)." },
      }));
      return;
    }
    setBusyProvider(pid);
    try {
      await addCustomCloudModel(pid, cleanId, draft.label.trim(), draft.vision, true);
      setCustomModelDraft(prev => ({ ...prev, [pid]: { id: "", label: "", vision: true } }));
      setFeedback(prev => ({ ...prev, [pid]: { ok: true, text: `Modello personalizzato «${cleanId}» aggiunto.` } }));
      await onChanged();
    } catch (err) {
      setFeedback(prev => ({ ...prev, [pid]: { ok: false, text: `Errore modello: ${String(err)}` } }));
    } finally {
      setBusyProvider(null);
    }
  }

  async function handleRemoveCustomModel(pid: CloudProviderId, modelId: string) {
    setBusyProvider(pid);
    try {
      await deleteCustomCloudModel(pid, modelId);
      setFeedback(prev => ({ ...prev, [pid]: { ok: true, text: `Modello «${modelId}» rimosso.` } }));
      await onChanged();
    } catch (err) {
      setFeedback(prev => ({ ...prev, [pid]: { ok: false, text: `Errore rimozione: ${String(err)}` } }));
    } finally {
      setBusyProvider(null);
    }
  }

  const configuredCount = providers.filter(p => p.configured).length;

  return (
    <section className="arena-card arena-drawer frontier-drawer" aria-label="Modelli di Frontiera (API Key)">
      <div className="arena-card-head">
        <div>
          <h3>
            <KeyRound size={15} aria-hidden="true" /> Modelli di Frontiera (API Key · 0 VRAM)
          </h3>
          <p className="arena-sub">
            Inserisci le tue API key per confrontare i modelli locali con <b>Anthropic Claude</b>, <b>OpenAI ChatGPT</b>, <b>DeepSeek</b> e <b>Google Gemini</b> sulla stessa Prova Unica da 32 task.
            {" "}
            <span className="frontier-sec-inline">
              <ShieldCheck size={12} aria-hidden="true" /> Cifrate localmente con Windows DPAPI ({configuredCount}/{providers.length} attivi)
            </span>
          </p>
        </div>
        <button type="button" className="arena-btn" onClick={onClose}>
          <X size={13} /> Chiudi
        </button>
      </div>

      <div className="frontier-grid">
        {providers.map(p => {
          const hint = PROVIDER_HINTS[p.id];
          const headingId = `${baseId}-h-${p.id}`;
          const inputId = `${baseId}-k-${p.id}`;
          const helpId = `${baseId}-help-${p.id}`;
          const isBusy = busyProvider === p.id;
          const isShown = !!revealed[p.id];
          const fb = feedback[p.id];
          const customDraft = customModelDraft[p.id] ?? { id: "", label: "", vision: p.id !== "deepseek" };

          return (
            <div key={p.id} className={`frontier-card${p.configured ? " configured" : ""}`}>
              <div className="frontier-card-head">
                <strong id={headingId}>{p.name}</strong>
                <span className={`arena-model-state ${p.configured ? "done" : "new"}`}>
                  {p.configured ? `Attivo (${p.hint})` : "Non configurato"}
                </span>
              </div>

              <form
                className="frontier-key-form"
                aria-labelledby={headingId}
                onSubmit={e => void handleSave(e, p.id)}
              >
                <label htmlFor={inputId} className="frontier-label">
                  API Key {p.name}
                </label>
                <span id={helpId} className="frontier-help">{hint.keyFormat}</span>

                <div className="frontier-input-row">
                  <div className="frontier-input-wrap">
                    <input
                      id={inputId}
                      name={`apikey_${p.id}`}
                      type={isShown ? "text" : "password"}
                      value={draftKeys[p.id] || ""}
                      placeholder={p.configured ? `Sostituisci chiave (${p.hint})…` : hint.placeholder}
                      minLength={8}
                      required
                      autoComplete="new-password"
                      autoCorrect="off"
                      autoCapitalize="none"
                      spellCheck={false}
                      aria-describedby={helpId}
                      disabled={isBusy}
                      onChange={e => {
                        setDraftKeys(prev => ({ ...prev, [p.id]: e.target.value }));
                        if (fb && !fb.ok) setFeedback(prev => {
                          const next = { ...prev };
                          delete next[p.id];
                          return next;
                        });
                      }}
                    />
                    <button
                      type="button"
                      className="frontier-eye-btn"
                      aria-pressed={isShown}
                      aria-label={isShown ? `Nascondi API key ${p.name}` : `Mostra API key ${p.name}`}
                      onClick={() => setRevealed(prev => ({ ...prev, [p.id]: !prev[p.id] }))}
                    >
                      {isShown ? <EyeOff size={14} aria-hidden="true" /> : <Eye size={14} aria-hidden="true" />}
                    </button>
                  </div>

                  <button type="submit" className="arena-btn primary" disabled={isBusy}>
                    <Check size={13} aria-hidden="true" /> Salva
                  </button>
                  {p.configured && (
                    <>
                      <button
                        type="button"
                        className="arena-btn"
                        disabled={isBusy}
                        onClick={() => void handleTest(p.id)}
                      >
                        Testa
                      </button>
                      <button
                        type="button"
                        className="arena-btn danger"
                        disabled={isBusy}
                        aria-label={`Rimuovi API key ${p.name}`}
                        title="Rimuovi chiave"
                        onClick={() => void handleDelete(p.id)}
                      >
                        <Trash2 size={12} aria-hidden="true" />
                      </button>
                    </>
                  )}
                </div>
              </form>

              {fb && (
                <div className={`frontier-feedback ${fb.ok ? "ok" : "err"}`} role="status" aria-live="polite">
                  {fb.text}
                </div>
              )}

              {/* Available preset & custom models for this provider */}
              <div className="frontier-models-list">
                {p.models.map(m => (
                  <span key={m.key} className={`frontier-model-pill${m.custom ? " custom" : ""}`} title={m.model_id}>
                    {m.label}
                    {m.custom && (
                      <button
                        type="button"
                        className="frontier-pill-rm"
                        aria-label={`Rimuovi modello ${m.model_id}`}
                        disabled={isBusy}
                        onClick={() => void handleRemoveCustomModel(p.id, m.model_id)}
                      >
                        <X size={10} aria-hidden="true" />
                      </button>
                    )}
                  </span>
                ))}
              </div>

              {p.configured && (
                <details className="frontier-custom-details">
                  <summary>
                    <Plus size={12} aria-hidden="true" /> Aggiungi un altro ID modello {p.name}
                  </summary>
                  <form className="frontier-custom-form" onSubmit={e => void handleAddCustomModel(e, p.id)}>
                    <label htmlFor={`${baseId}-cm-id-${p.id}`} className="frontier-label">
                      ID modello API
                    </label>
                    <div className="frontier-custom-row">
                      <input
                        id={`${baseId}-cm-id-${p.id}`}
                        name={`custom_model_id_${p.id}`}
                        type="text"
                        required
                        minLength={2}
                        placeholder={`es. ${hint.customExample}`}
                        autoCorrect="off"
                        autoCapitalize="none"
                        spellCheck={false}
                        value={customDraft.id}
                        disabled={isBusy}
                        onChange={e =>
                          setCustomModelDraft(prev => ({
                            ...prev,
                            [p.id]: { ...customDraft, id: e.target.value },
                          }))
                        }
                      />
                      <input
                        aria-label="Etichetta opzionale"
                        name={`custom_model_label_${p.id}`}
                        type="text"
                        placeholder="Nome visualizzato (opz.)"
                        value={customDraft.label}
                        disabled={isBusy}
                        onChange={e =>
                          setCustomModelDraft(prev => ({
                            ...prev,
                            [p.id]: { ...customDraft, label: e.target.value },
                          }))
                        }
                      />
                      <label className="frontier-vision-chk">
                        <input
                          type="checkbox"
                          checked={customDraft.vision}
                          onChange={e =>
                            setCustomModelDraft(prev => ({
                              ...prev,
                              [p.id]: { ...customDraft, vision: e.target.checked },
                            }))
                          }
                        />
                        <span>Vision</span>
                      </label>
                      <button type="submit" className="arena-btn" disabled={isBusy}>
                        Aggiungi
                      </button>
                    </div>
                  </form>
                </details>
              )}
            </div>
          );
        })}
      </div>
    </section>
  );
}
