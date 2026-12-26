import type { StoredMessage } from "./chat";

/** A message of the open chat. What was attached to it stays in memory: it is too big to be saved. */
export interface Message extends StoredMessage { images?: string[]; sources?: string; files?: File[] }

const MAX_FRAMES = 8;
const INTERRUPTED = "(risposta interrotta)";

/** The chat as the model must read it: whole, and with the two voices always taking turns. */
export function forModel(messages: readonly Message[]): Message[] {
  const seen: Message[] = [];
  messages.forEach((message, index) => {
    const added = message.additions?.length ? `\n\n[Aggiunto dopo]\n${message.additions.join("\n\n")}` : "";
    const read = message.sources && index + 1 < messages.length ? `${message.sources}\n\n` : "";
    const content = message.role === "assistant" ? message.content.trim() || INTERRUPTED : `${read}${message.content}${added}`;
    const before = seen.at(-1);
    if (before?.role === message.role) {
      seen[seen.length - 1] = { ...message, content: `${before.content}\n\n${content}`, images: [...before.images ?? [], ...message.images ?? []] };
    } else {
      seen.push({ ...message, content });
    }
  });
  return seen;
}

/** A chat saved while Prism was working ends with a question: say that its answer never came. */
export function repaired(messages: StoredMessage[]): StoredMessage[] {
  return messages.at(-1)?.role === "user" ? [...messages, { role: "assistant", content: "", stopped: "closed" }] : messages;
}

/** The work of the agent that the next message goes on with. */
export function unfinishedRun(messages: readonly Message[]): string | undefined {
  const last = messages.at(-1);
  return last?.role === "assistant" ? last.runId : undefined;
}

/** The answer of the agent that the newest message comes after, and how many messages were said since. */
export function followedAnswer(messages: readonly Message[]): { follows: string; newer: number } | undefined {
  const at = messages.findLastIndex(message => message.role === "assistant" && !!message.answerId);
  return at < 0 || at === messages.length - 1 ? undefined : { follows: messages[at]!.answerId!, newer: messages.length - 1 - at };
}

/** The chat up to the last question, when its answer was cut short: the new answer takes that place. */
export function withoutReply(messages: Message[]): Message[] {
  const last = messages.at(-1);
  return last?.role === "assistant" && last.stopped ? messages.slice(0, -1) : messages;
}

/** Words written while the answer was being prepared belong to the request it answers. */
export function withAdditions(messages: Message[], added: readonly string[]): Message[] {
  const last = messages.at(-1);
  return added.length && last?.role === "user"
    ? [...messages.slice(0, -1), { ...last, additions: [...last.additions ?? [], ...added] }] : messages;
}

/** Work found again after a restart belongs to the answer that was cut short. */
export function withRun(messages: Message[], runId: string): Message[] {
  const last = messages.at(-1);
  return last?.role === "assistant" && last.stopped ? [...messages.slice(0, -1), { ...last, runId }] : messages;
}

/** Written while Prism was busy: it goes in as soon as it can be read. */
export interface Queued { id: string; text: string; files: File[] }

export function together(queue: readonly Queued[]): { text: string; files: File[] } {
  return { text: queue.map(item => item.text).filter(Boolean).join("\n\n"), files: queue.flatMap(item => item.files) };
}

export function onDisk(messages: readonly Message[]): StoredMessage[] {
  return messages.map(({ images: _i, sources: _s, files: _f, agentSteps: _a, previewDataUrl: _p, ...message }) => message);
}

/** Longest side of the pictures sent to the model: a single one keeps its small print readable. */
export function imageEdge(count: number): number {
  return count <= 1 ? 1280 : count <= 3 ? 1024 : 768;
}

export function framesPerVideo(videos: number, images: number): number {
  return Math.max(1, Math.min(MAX_FRAMES, Math.floor((MAX_FRAMES - images) / Math.max(1, videos))));
}

export function frameTimes(duration: number, count: number): number[] {
  return Array.from({ length: count }, (_, index) => duration * (index + 0.5) / count);
}

/** Every picture pasted from the clipboard is called image.png. */
export function pastedName(file: { name: string; type: string }, number: number): string {
  return /^image\.\w+$/i.test(file.name) ? `incollata-${number}.${file.name.split(".").pop()!.toLowerCase()}` : file.name;
}

const FILE_WORK = new RegExp([
  "\\b(?:usa|metti|inserisci|aggiungi|sostituisci|modifica|correggi|converti|trasforma|ritaglia|ridimensiona|comprimi|salva|copia|incolla|importa|carica|integra|ritocca|unisci|dividi|compila|rinomina|estrai|firma|traduci)(?:l[aoie]|mi|ci|ne)?\\b",
  "\\b(?:usare|mettere|inserire|aggiungere|sostituire|modificare|correggere|convertire|trasformare|ritagliare|ridimensionare|comprimere|salvare|copiare|importare|caricare|integrare|unire|dividere|compilare|rinominare|estrarre)\\b",
  "\\b(?:use|put|insert|add|replace|edit|fix|convert|crop|resize|compress|save|copy|import|merge|split|fill in|rename|extract)\\b",
].join("|"), "i");

/** The request works on the attached files, it does not only ask about them: the project needs its own copy. */
export function usesAttachments(message: string): boolean {
  return FILE_WORK.test(message);
}

/** While the agent waits for a yes, the person can also answer in words. Anything but a plain yes is a no with its reason. */
export function answersApproval(text: string): "approved" | "denied" {
  return /^(?:(?:s[iì]|ok(?:ay)?|va bene|yes|certo)[\s,]*)?(?:s[iì]|ok(?:ay)?|va bene|yes|certo|procedi|approv[oa](?:to)?|vai|fallo|go ahead)[\s.!]*$/i.test(text.trim()) ? "approved" : "denied";
}

export function enterSends(event: { key: string; shiftKey: boolean; isComposing?: boolean }): boolean {
  return event.key === "Enter" && !event.shiftKey && !event.isComposing;
}
