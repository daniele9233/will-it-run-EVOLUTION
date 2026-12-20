import { t } from "./i18n";
import type { useMedia } from "../components/Media";

export function sections(){
  return {
    home:t("Home"), chat:t("Chat"), studio3d:t("Studio 3D"), images:t("Images"), videos:t("Videos"),
    llm:t("LLM"),graph:t("Graph"),clone:t("Clone a site"),hardware:t("Hardware"),models:t("Models"),
    benchmarks:t("Benchmarks"),downloads:t("Downloads"),
    brain:t("Memory"),logs:t("Logs"),settings:t("Settings"),
  };
}
export type Page = keyof ReturnType<typeof sections>;
export const pages = Object.keys(sections()) as Page[];
export const primary:Page[] = ["home","llm","graph","chat","studio3d","images","videos"];
export const isPage = (s:string):s is Page => pages.some(p=>p===s);
export type LocalMedia = ReturnType<typeof useMedia>;
export interface Workspace {
  page: Page;
  go: (p:Page)=>void;
  media:LocalMedia;
  playing:boolean;
  toggle:()=>void;
  menu:()=>void;
  replay:()=>void;
}
