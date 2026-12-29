import { useEffect, useState } from "react";
import { invoke, isTauri } from "@tauri-apps/api/core";
import { ExternalLink, X } from "lucide-react";
import { getRuntimeUpdates, type RuntimeUpdateItem } from "../lib/core";
import { t } from "../lib/i18n";

const CHECK_INTERVAL_MS = 24 * 60 * 60 * 1000;
const STARTUP_DELAY_MS = 2500;
const DISMISS_KEY = "prism.runtimeUpdates.dismissed";

export function updateSignature(updates: RuntimeUpdateItem[]): string {
  return updates
    .map(u => `${u.id}:${u.installed_version ?? "?"}->${u.latest_version ?? "?"}`)
    .sort()
    .join("|");
}

function readDismissed(): string {
  try {
    return sessionStorage.getItem(DISMISS_KEY) ?? "";
  } catch {
    return "";
  }
}

function openReleaseUrl(url: string | null | undefined) {
  if (!url) return;
  if (isTauri()) {
    void invoke("computer_execute", {
      action: { action: "open_url", target: url, args: [] },
    }).catch(() => {
      window.open(url, "_blank", "noopener,noreferrer");
    });
    return;
  }
  window.open(url, "_blank", "noopener,noreferrer");
}

export function RuntimeUpdateNotice({ active }: { active: boolean }) {
  const [updates, setUpdates] = useState<RuntimeUpdateItem[]>([]);
  const [dismissedSig, setDismissedSig] = useState<string>(readDismissed);

  useEffect(() => {
    if (!active || !isTauri()) return;
    let cancelled = false;

    const runCheck = () => {
      void getRuntimeUpdates().then(res => {
        if (!cancelled && res) {
          setUpdates(res.updates ?? []);
        }
      });
    };

    const initialTimer = window.setTimeout(runCheck, STARTUP_DELAY_MS);
    const intervalTimer = window.setInterval(runCheck, CHECK_INTERVAL_MS);
    return () => {
      cancelled = true;
      window.clearTimeout(initialTimer);
      window.clearInterval(intervalTimer);
    };
  }, [active]);

  if (!active || updates.length === 0) return null;
  const sig = updateSignature(updates);
  if (dismissedSig === sig) return null;

  const heading = updates.length === 1
    ? t("Engine update available")
    : t("Engine updates available");

  return (
    <aside className="runtime-update-notice" role="status" aria-live="polite">
      <span className="runtime-update-dot" aria-hidden="true">●</span>
      <span className="runtime-update-label">{heading}:</span>
      <div className="runtime-update-items">
        {updates.map(item => (
          <button
            key={item.id}
            type="button"
            className="runtime-update-link"
            title={t("Open release page for {name}", { name: item.name })}
            onClick={() => openReleaseUrl(item.release_url)}
          >
            <strong>{item.name}</strong>
            <span>{item.installed_version ?? "?"} → {item.latest_version}</span>
            <ExternalLink size={12} aria-hidden="true" />
          </button>
        ))}
      </div>
      <button
        type="button"
        className="runtime-update-close"
        aria-label={t("Dismiss")}
        title={t("Dismiss")}
        onClick={() => {
          setDismissedSig(sig);
          try { sessionStorage.setItem(DISMISS_KEY, sig); } catch { /* ignore */ }
        }}
      >
        <X size={14} aria-hidden="true" />
      </button>
    </aside>
  );
}
