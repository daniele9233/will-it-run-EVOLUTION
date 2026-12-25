import { Check, ChevronRight, Circle, FileDiff, Redo2, Square, SquareTerminal, Undo2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { answerChanges, backgroundTasks, stopBackgroundTask, undoChanges, type BackgroundTask, type ChangedFile, type TodoItem } from "../lib/core";
import { t } from "../lib/i18n";

/** The parts of the work, as the model listed them. */
export function TodoList({ items }: { items: TodoItem[] }) {
  const done = items.filter(item => item.done).length;
  const now = items.findIndex(item => !item.done);
  return <section className="chat-todo" aria-label={t("Parts of the work")}>
    <small>{t("Done {n} of {all}", { n: done, all: items.length })}</small>
    <ul>{items.map((item, index) => <li key={index} className={item.done ? "done" : index === now ? "now" : ""}>
      {item.done ? <Check aria-label={t("Done")}/> : <Circle aria-hidden="true"/>}<span>{item.text}</span>
    </li>)}</ul>
  </section>;
}

function Lines({ diff }: { diff: string }) {
  return <pre className="chat-diff">{diff.split("\n").map((line, index) =>
    <span key={index} className={line.startsWith("+") ? "plus" : line.startsWith("-") ? "minus" : line.startsWith("@@") ? "place" : ""}>{line || " "}</span>)}</pre>;
}

const kindOf = (file: ChangedFile): string => file.kind === "created" ? t("new") : file.kind === "deleted" ? t("deleted") : t("changed");

/** The files an answer changed: line by line, with a way to undo them all. */
export function AnswerChanges({ sessionId, changes, busy, onChange }: {
  sessionId: string; changes: { id: string; files: ChangedFile[] }; busy: boolean; onChange: () => void;
}) {
  const [found, setFound] = useState<{ undone: boolean; files: ChangedFile[] } | null>(null);
  const [note, setNote] = useState("");
  const [working, setWorking] = useState(false);
  const { files } = changes;
  const added = files.reduce((sum, file) => sum + file.added, 0);
  const removed = files.reduce((sum, file) => sum + file.removed, 0);

  const look = useCallback(async () => {
    try { setFound(await answerChanges(sessionId, changes.id)); } catch (failure) { setNote(String(failure)); }
  }, [sessionId, changes.id]);

  async function swap() {
    setWorking(true);
    try {
      const undone = found?.undone ?? (await answerChanges(sessionId, changes.id)).undone;
      const result = await undoChanges(sessionId, changes.id, undone);
      setNote([
        !result.done.length ? "" : result.undone ? t("{n} files are as before this answer.", { n: result.done.length })
          : t("{n} files are again as this answer left them.", { n: result.done.length }),
        result.skipped.length ? t("Not touched, because they changed later: {names}", { names: result.skipped.join(", ") }) : "",
      ].filter(Boolean).join(" "));
      await look();
      onChange();
    } catch (failure) { setNote(String(failure)); } finally { setWorking(false); }
  }

  return <details className="chat-changes" onToggle={event => { if (event.currentTarget.open && !found) void look(); }}>
    <summary><ChevronRight aria-hidden="true"/><FileDiff aria-hidden="true"/> {t("Files changed: {n}", { n: files.length })}
      <span className="plus">+{added}</span> <span className="minus">−{removed}</span>{found?.undone && <em>{t("undone")}</em>}
      <button type="button" disabled={busy || working} onClick={event => { event.preventDefault(); void swap(); }}>
        {found?.undone ? <><Redo2 aria-hidden="true"/>{t("Put back")}</> : <><Undo2 aria-hidden="true"/>{t("Undo changes")}</>}</button>
    </summary>
    {note && <p role="status">{note}</p>}
    {(found?.files ?? files).map(file => <details key={file.path}>
      <summary><ChevronRight aria-hidden="true"/><code>{file.path}</code> <small>{kindOf(file)}</small> <span className="plus">+{file.added}</span> <span className="minus">−{file.removed}</span></summary>
      {file.diff ? <Lines diff={file.diff}/> : found && <p>{t("This file has no lines to show.")}</p>}
    </details>)}
  </details>;
}

/** Servers and other commands that Prism left running in this chat. */
export function RunningCommands({ sessionId, busy }: { sessionId: string; busy: boolean }) {
  const [tasks, setTasks] = useState<BackgroundTask[]>([]);
  const some = tasks.length > 0;
  useEffect(() => {
    let live = true;
    const look = () => void backgroundTasks(sessionId).then(found => { if (live) setTasks(found); }, () => undefined);
    look();
    const timer = busy || some ? setInterval(look, 4000) : undefined;
    return () => { live = false; clearInterval(timer); };
  }, [sessionId, busy, some]);
  if (!some) return null;
  return <div className="chat-running" aria-label={t("Running commands")}>
    {tasks.map(task => <span key={task.id} title={task.command}><SquareTerminal aria-hidden="true"/><code>{task.command}</code>
      <button type="button" onClick={() => void stopBackgroundTask(sessionId, task.id).then(() => setTasks(current => current.filter(item => item.id !== task.id)))}>
        <Square aria-hidden="true"/>{t("Stop")}</button></span>)}
  </div>;
}
