import { ChevronLeft, ChevronRight, Film, ImageOff, Trash2, Upload, X } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState, type DragEvent } from "react";

import { t } from "../lib/i18n";
import { mediaKind, type MediaKind } from "../lib/media";
import "./media.css";

export interface MediaItem {
  id: string;
  name: string;
  url: string;
  kind: MediaKind;
}

export function useMedia(onExternalDrop?: (files: File[]) => boolean) {
  const input = useRef<HTMLInputElement>(null);
  const urls = useRef(new Set<string>());
  const dragDepth = useRef(0);
  const [items, setItems] = useState<MediaItem[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const [warning, setWarning] = useState("");

  useEffect(() => {
    const live = urls.current;
    // A drop outside the root must never replace the preview with a local file.
    const preventNavigation = (event: globalThis.DragEvent) => event.preventDefault();
    const endDrag = () => {
      dragDepth.current = 0;
      setDragging(false);
    };
    window.addEventListener("dragover", preventNavigation);
    window.addEventListener("drop", preventNavigation);
    window.addEventListener("drop", endDrag);
    window.addEventListener("dragend", endDrag);
    return () => {
      window.removeEventListener("dragover", preventNavigation);
      window.removeEventListener("drop", preventNavigation);
      window.removeEventListener("drop", endDrag);
      window.removeEventListener("dragend", endDrag);
      live.forEach((url) => URL.revokeObjectURL(url));
      live.clear();
    };
  }, []);

  function openPicker(kind?: MediaKind) {
    if (!input.current) return;
    input.current.accept = kind === "image" ? "image/*" : kind === "video" ? "video/*" : "image/*,video/*";
    input.current.click();
  }

  function add(files: FileList, accept = "image/*,video/*") {
    const added: MediaItem[] = [];
    const rejected: string[] = [];
    for (const file of files) {
      const kind = mediaKind(file);
      if (!kind || !accept.includes(kind + "/*")) {
        rejected.push(file.name);
        continue;
      }
      const url = URL.createObjectURL(file);
      urls.current.add(url);
      added.push({ id: url, name: file.name, url, kind });
    }
    if (added.length) setItems((current) => [...current, ...added]);
    const hint = accept === "image/*" ? t("Choose a photo.") : accept === "video/*"
      ? t("Choose a video.") : t("Choose a photo or video.");
    setWarning(rejected.length ? t("Skipped {file}. {hint}", { file: rejected[0]!, hint }) : "");
  }

  function remove(id: string) {
    const index = items.findIndex((item) => item.id === id);
    if (index < 0) return;
    if (id === selected) setSelected(items[index + 1]?.id ?? items[index - 1]?.id ?? null);
    setItems((current) => current.filter((entry) => entry.id !== id));
    if (urls.current.delete(id)) URL.revokeObjectURL(id);
  }

  const dropProps = {
    onDragEnter(event: DragEvent) {
      if (!event.dataTransfer.types.includes("Files")) return;
      event.preventDefault();
      dragDepth.current++;
      setDragging(true);
    },
    onDragOver(event: DragEvent) {
      event.preventDefault();
      if (event.dataTransfer.types.includes("Files")) event.dataTransfer.dropEffect = "copy";
    },
    onDragLeave() {
      dragDepth.current = Math.max(0, dragDepth.current - 1);
      if (!dragDepth.current) setDragging(false);
    },
    onDrop(event: DragEvent) {
      event.preventDefault();
      dragDepth.current = 0;
      setDragging(false);
      if (event.dataTransfer.files.length) {
        const dropped = Array.from(event.dataTransfer.files);
        if (onExternalDrop && onExternalDrop(dropped)) return;
        add(event.dataTransfer.files);
      }
    },
  };

  const signals = (
    <>
      {dragging && (
        <div className="kd-media-drop" role="status">
          <Upload size={27} aria-hidden />
          {t("Drop any file here")}
        </div>
      )}
      {warning && (
        <div className="kd-media-warning" role="alert">
          <span>{warning}</span>
          <button type="button" onClick={() => setWarning("")} aria-label={t("Dismiss")}><X size={16} /></button>
        </div>
      )}
    </>
  );

  const index = items.findIndex((item) => item.id === selected);
  const active = items[index];
  const overlays = (
    <>
      <input
        hidden
        type="file"
        accept="image/*,video/*"
        multiple
        ref={input}
        aria-label={t("Select photos and videos")}
        onChange={({ currentTarget }) => {
          if (currentTarget.files?.length) add(currentTarget.files, currentTarget.accept);
          currentTarget.value = "";
        }}
      />
      {active ? (
        <MediaViewer
          item={active}
          index={index}
          length={items.length}
          move={(delta) => setSelected(items[(index + delta + items.length) % items.length]!.id)}
          remove={() => remove(active.id)}
          close={() => setSelected(null)}
        >
          {signals}
        </MediaViewer>
      ) : signals}
    </>
  );

  return { items, openPicker, remove, preview: (id: string) => setSelected(id), overlays, dropProps };
}

function MediaContent({ item, thumb = false }: { item: MediaItem; thumb?: boolean }) {
  const [failed, setFailed] = useState(false);
  if (failed) {
    return (
      <span className="kd-media-failed" role="status">
        <ImageOff size={thumb ? 17 : 26} aria-hidden />
        {!thumb && t("This browser cannot display the file. Try another format.")}
      </span>
    );
  }
  return item.kind === "image"
    ? <img src={item.url} alt={thumb ? "" : item.name} draggable={false} onError={() => setFailed(true)} />
    : <video src={item.url} aria-label={item.name} playsInline muted={thumb} controls={!thumb}
        preload="metadata" onError={() => setFailed(true)} />;
}

function MediaViewer({ item, index, length, move, remove, close, children }: {
  item: MediaItem;
  index: number;
  length: number;
  move: (delta: number) => void;
  remove: () => void;
  close: () => void;
  children: React.ReactNode;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const el = dialog.current!;
    el.showModal();
    return () => el.close();
  }, []);
  return (
    <dialog
      className="kd-media-viewer"
      ref={dialog}
      aria-label={t("Local preview")}
      onCancel={(event) => { event.preventDefault(); close(); }}
      onClick={(event) => { if (event.target === event.currentTarget) close(); }}
      onKeyDown={(event) => {
        event.stopPropagation();
        // Keep native video seeking available when the player has focus.
        if (event.target instanceof HTMLVideoElement || length < 2) return;
        if (event.key === "ArrowRight") move(1);
        if (event.key === "ArrowLeft") move(-1);
      }}
    >
      <div className="kd-media-head">
        <span>{item.kind === "image" ? t("Photo") : t("Video")}</span>
        <bdi title={item.name} aria-live="polite">{item.name}</bdi>
        <button type="button" onClick={close} aria-label={t("Close preview")}><X size={18} /></button>
      </div>
      <div className="kd-media-frame"><MediaContent item={item} key={item.id} /></div>
      <div className="kd-media-foot">
        <button type="button" aria-label={t("Previous file")} disabled={length < 2} onClick={() => move(-1)}>
          <ChevronLeft size={17} />
        </button>
        <output>{index + 1} / {length}</output>
        <button type="button" aria-label={t("Next file")} disabled={length < 2} onClick={() => move(1)}>
          <ChevronRight size={17} />
        </button>
        <button type="button" onClick={remove} className="kd-media-remove"><Trash2 size={14} />{t("Remove")}</button>
      </div>
      {children}
    </dialog>
  );
}

export function MediaStrip({ media }: { media: ReturnType<typeof useMedia> }) {
  if (!media.items.length) return null;
  return (
    <ul className="kd-media-strip" aria-label={t("Attached files")}>
      {media.items.map((item) => (
        <li key={item.id}>
          <button type="button" className="kd-media-open" onClick={() => media.preview(item.id)}
            title={item.name} aria-label={t("Preview {file}", { file: item.name })}>
            <span className="kd-media-thumb">
              <MediaContent item={item} thumb />
              {item.kind === "video" && <Film className="kd-media-film" size={14} aria-hidden />}
            </span>
            <bdi>{item.name}</bdi>
          </button>
          <button type="button" aria-label={t("Remove {file}", { file: item.name })}
            className="kd-media-remove" onClick={() => media.remove(item.id)}><X size={14} /></button>
        </li>
      ))}
    </ul>
  );
}
