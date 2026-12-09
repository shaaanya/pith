import { X } from "lucide-react";
import { useEffect, useRef, useState } from "react";

const GENERIC = /^image\.[a-z0-9]+$/i;
const EXT: Record<string, string> = { "image/jpeg": "jpg", "image/svg+xml": "svg" };

const two = (n: number) => String(n).padStart(2, "0");

/**
 * Name for a clipboard file. Browsers call every pasted screenshot `image.png`, so those get a
 * timestamped name; `n` keeps files named in the same second apart. Other names are kept.
 */
export function pastedName(file: File, now: Date, n = 0): string {
  if (!GENERIC.test(file.name)) return file.name;
  const day = `${now.getFullYear()}${two(now.getMonth() + 1)}${two(now.getDate())}`;
  const time = `${two(now.getHours())}${two(now.getMinutes())}${two(now.getSeconds())}`;
  const ext = EXT[file.type] ?? file.type.split("/")[1]?.replace(/\+.*/, "") ?? "bin";
  return `pasted-${day}-${time}${n ? `-${n + 1}` : ""}.${ext}`;
}

let run = { sec: -1, n: 0 };

/** Position of a generic file among those named in the same second, across pastes. */
function nextInSecond(now: Date): number {
  const sec = Math.floor(now.getTime() / 1000);
  run = sec === run.sec ? { sec, n: run.n + 1 } : { sec, n: 0 };
  return run.n;
}

/** Files on a paste event, renamed with `pastedName`. Empty when the clipboard holds only text. */
export function clipboardFiles(data: DataTransfer | null, now = new Date()): File[] {
  return [...(data?.files ?? [])].map((f) => {
    const name = pastedName(f, now, GENERIC.test(f.name) ? nextInSecond(now) : 0);
    return name === f.name ? f : new File([f], name, { type: f.type, lastModified: f.lastModified });
  });
}

/** True when a paste target is somewhere the user is already typing. */
export const isEditable = (t: EventTarget | null) => t instanceof Element && !!t.closest("input, textarea, select, [contenteditable]");

const THUMB = 64;

/** A small preview drawn onto a canvas: the page policy allows no blob: or data: images. */
function Thumb({ file }: { file: File }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [ready, setReady] = useState(false);
  useEffect(() => {
    let gone = false;
    let bitmap: ImageBitmap | undefined;
    createImageBitmap(file)
      .then((b) => {
        const ctx = canvas.current?.getContext("2d");
        if (gone || !ctx) return b.close();
        bitmap = b;
        const k = Math.max(THUMB / b.width, THUMB / b.height);
        ctx.drawImage(b, (THUMB - b.width * k) / 2, (THUMB - b.height * k) / 2, b.width * k, b.height * k);
        setReady(true);
      })
      .catch(() => undefined);
    return () => {
      gone = true;
      bitmap?.close();
    };
  }, [file]);
  return <canvas ref={canvas} width={THUMB} height={THUMB} aria-hidden hidden={!ready} className="size-8 shrink-0 rounded" />;
}

/** The attached files as removable chips; images show a small thumbnail. */
export function FileChips({ files, onRemove }: { files: File[]; onRemove: (i: number) => void }) {
  if (files.length === 0) return null;
  return (
    <ul className="mt-2 space-y-1">
      {files.map((f, i) => (
        <li key={`${f.name}-${i}`} className="flex items-center justify-between gap-2 rounded-md bg-panel px-2.5 py-1 text-[13px]">
          {f.type.startsWith("image/") && <Thumb file={f} />}
          <span className="min-w-0 flex-1 truncate">{f.name}</span>
          <button type="button" aria-label={`Remove ${f.name}`} className="text-mut hover:text-ink" onClick={() => onRemove(i)}>
            <X className="size-3.5" />
          </button>
        </li>
      ))}
    </ul>
  );
}
