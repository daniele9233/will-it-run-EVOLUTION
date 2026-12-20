import { version } from "../../src-tauri/tauri.conf.json";

export function AppVersion() {
  return <small className="app-version">v{version}</small>;
}
