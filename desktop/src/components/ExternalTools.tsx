import { Globe, Plug, Plus, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";

import { addToolServer, changeToolServer, removeToolServer, toolServers, webAllowed, type ToolServer } from "../lib/core";
import { t } from "../lib/i18n";
import { formatStudio3DError } from "../lib/studio3d";
import { Permissions } from "./Permissions";

/** Programs and services that give the agent more tools. */
export function ExternalTools({ servers, show }: { servers: ToolServer[]; show: (servers: ToolServer[]) => void }) {
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const [source, setSource] = useState("");
  const [secrets, setSecrets] = useState("");
  const [removing, setRemoving] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [web, setWeb] = useState(false);
  const json = source.trim().startsWith("{");

  async function run(work: () => Promise<ToolServer[]>): Promise<boolean> {
    setBusy(true);
    setError("");
    try { show(await work()); return true; }
    catch (failure) { setError(formatStudio3DError(failure)); return false; }
    finally { setBusy(false); }
  }

  useEffect(() => {
    void toolServers(true).then(show).catch(() => undefined);
    void webAllowed().then(setWeb).catch(() => undefined);
    // Only when the settings open: afterwards every change brings the new state with it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function state(server: ToolServer) {
    if (server.state === "error") return <span className="pink">{server.error}</span>;
    if (server.state === "ready") return <span className="green" title={server.tool_names.join(", ")}>{t("{n} tools ready", { n: server.tools })}</span>;
    return <span className="muted">{server.state === "off" ? t("Switched off") : t("Connecting…")}</span>;
  }

  async function changeWeb() {
    setError("");
    try { setWeb(await webAllowed(!web)); }
    catch (failure) { setError(formatStudio3DError(failure)); }
  }

  return <>
    <h3>{t("Web")}</h3>
    <p>{t("In chat the agent can search the web and read its pages. The words it searches go to DuckDuckGo, the addresses to the sites it opens.")}</p>
    <article className="tool-server">
      <header><Globe size={14} aria-hidden="true"/><b>{t("Web search and reading")}</b><span className="muted">{web ? t("It does not ask") : t("It asks at every request")}</span></header>
      <div className="tool-server-controls">
        <button type="button" className="tool-toggle" aria-pressed={web} onClick={() => void changeWeb()}>{t("Always allow the web")}</button>
      </div>
    </article>
    <Permissions/>
    <h3>{t("External tools")}</h3>
    <p>{t("Connect programs and services that speak MCP, such as GitHub, Notion, a database or a calendar: the agent can use them in chat.")}</p>
    {servers.map(server => <article key={server.name} className="tool-server">
      <header>
        <Plug size={14} aria-hidden="true"/><b>{server.name}</b>{state(server)}
      </header>
      <code title={server.where}>{server.where}</code>
      <div className="tool-server-controls">
        <button type="button" className="tool-toggle" aria-pressed={server.enabled} disabled={busy}
          onClick={() => void run(() => changeToolServer(server.name, { enabled: !server.enabled }))}>{t("Use in chat")}</button>
        <button type="button" className="tool-toggle" aria-pressed={server.ask} disabled={busy}
          title={t("When off, its tools act without asking, even to delete.")}
          onClick={() => void run(() => changeToolServer(server.name, { ask: !server.ask }))}>{t("Ask before acting")}</button>
        {removing === server.name ? <>
          <button type="button" className="core-btn pink" disabled={busy} onClick={() => { setRemoving(""); void run(() => removeToolServer(server.name)); }}>{t("Remove")}</button>
          <button type="button" className="core-btn" onClick={() => setRemoving("")}>{t("Cancel")}</button>
        </> : <button type="button" className="core-btn" disabled={busy} aria-label={`${t("Remove")} ${server.name}`} onClick={() => setRemoving(server.name)}><Trash2 size={14}/></button>}
      </div>
    </article>)}
    {adding ? <form className="tool-server-form" onSubmit={event => {
      event.preventDefault();
      void run(() => addToolServer(name, source, secrets)).then(added => {
        if (added) { setAdding(false); setName(""); setSource(""); setSecrets(""); }
      });
    }}>
      <label>{t("Command, address or JSON")}
        <textarea rows={3} required value={source} spellCheck={false} onChange={event => setSource(event.target.value)}
          placeholder={"npx -y @modelcontextprotocol/server-memory\nhttps://…/mcp\n{ \"mcpServers\": { … } }"}/></label>
      {!json && <>
        <label>{t("Name")}<input type="text" required maxLength={40} value={name} onChange={event => setName(event.target.value)}/></label>
        <label>{t("Keys, one per line: NAME=value")}
          <textarea rows={2} className="tool-secrets" autoComplete="off" value={secrets} spellCheck={false} onChange={event => setSecrets(event.target.value)}/></label>
      </>}
      <small>{t("It acts with your permissions: add only what you trust. Keys are stored encrypted on this PC.")}</small>
      <div className="tool-server-controls">
        <button type="submit" className="core-btn green" disabled={busy}>{busy ? t("Connecting…") : t("Connect")}</button>
        <button type="button" className="core-btn" onClick={() => { setAdding(false); setError(""); }}>{t("Cancel")}</button>
      </div>
    </form> : <button type="button" className="green" onClick={() => setAdding(true)}><Plus/>{t("Add a tool")}</button>}
    {error && <p role="alert" className="pink">{error}</p>}
  </>;
}
