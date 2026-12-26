import { Trash2 } from "lucide-react";
import { useEffect, useState } from "react";

import { permissionsGiven, type GivenPermission } from "../lib/core";
import { t } from "../lib/i18n";
import { formatStudio3DError } from "../lib/studio3d";

const what = (kind: GivenPermission["kind"]) => ({
  command: t("This exact command"), prefix: t("Commands that start like this"), tool: t("External tool"), open: t("Start this program"),
  read: t("Read in this folder"), write: t("Read and write in this folder"),
})[kind];

/** What the person allowed for good, project by project, with a way to take it back. */
export function Permissions() {
  const [given, setGiven] = useState<GivenPermission[]>([]);
  const [error, setError] = useState("");

  async function takeBack(id: string) {
    setError("");
    try { setGiven(await permissionsGiven(id)); }
    catch (failure) { setError(formatStudio3DError(failure)); }
  }

  useEffect(() => { void permissionsGiven().then(setGiven).catch(() => undefined); }, []);

  const projects = [...new Set(given.map(item => item.project))].sort();
  return <>
    <h3>{t("Remembered permissions")}</h3>
    <p>{t("What you allowed for good while chatting. Each one is good for its project only.")}</p>
    {!given.length && <p className="muted">{t("None yet: Prism offers it when it asks for your permission.")}</p>}
    {projects.map(project => <article key={project} className="tool-server">
      <header><b title={project}>{project || t("Chats without a project")}</b></header>
      {given.filter(item => item.project === project).map(item => <div key={item.id} className="given-permission">
        <code title={item.shown}>{item.shown}</code><small className="muted">{what(item.kind)}</small>
        <button type="button" className="core-btn" aria-label={`${t("Take back")} ${item.shown}`} title={t("Take back")} onClick={() => void takeBack(item.id)}><Trash2 size={14}/></button>
      </div>)}
    </article>)}
    {error && <p role="alert" className="pink">{error}</p>}
  </>;
}
