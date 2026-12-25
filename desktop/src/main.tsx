import { createRoot } from "react-dom/client";
import { App } from "./App";
import { openChats } from "./lib/chat-store";
import "./styles.css";

void openChats().catch(failure => console.error("Chats not read:", failure))
  .finally(() => createRoot(document.getElementById("root")!).render(<App/>));
