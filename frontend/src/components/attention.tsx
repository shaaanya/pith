import { ExternalLink, RotateCcw, ClipboardPaste, Paperclip, Trash2 } from "lucide-react";
import { useRef, useState, type ReactNode } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { zodResolver } from "@hookform/resolvers/zod";
import { captionOf, COOKIE_HELP, explainError, needsLogin, when } from "@/lib/format";
import { useAttach, useClarify, useRemoveInbox, useRetry } from "@/lib/queries";
import type { InboxRow } from "@/lib/schemas";
import { safeHref } from "@/lib/utils";
import { ApiError } from "@/lib/api";
import { Confirm } from "./overlay";
import { Button, Chip, Textarea } from "./ui";
import { useToast } from "./toast";

const Pasted = z.object({ text: z.string().trim().min(1, "Paste the text you want Pith to use.") });

/** Retry/recover actions for one failed or waiting item, in plain language. */
export function useRecover() {
  const retry = useRetry();
  const clarify = useClarify();
  const remove = useRemoveInbox();
  const attach = useAttach();
  const toast = useToast();
  const fail = (e: unknown) => toast(e instanceof ApiError ? e.message : "That did not work.", { bad: true });
  return {
    busy: retry.isPending || clarify.isPending || remove.isPending || attach.isPending,
    remove: (id: string, done?: () => void) => remove.mutate(id, { onSuccess: () => (toast("Removed."), done?.()), onError: fail }),
    retry: (id: string) => retry.mutate(id, { onSuccess: () => toast("Trying again."), onError: fail }),
    clarify: (id: string, text: string, done?: () => void) =>
      clarify.mutate({ id, text }, { onSuccess: () => (toast("Queued with your text."), done?.()), onError: fail }),
    attach: (id: string, file: File) => attach.mutate({ id, file }, { onSuccess: () => toast("Queued with your file."), onError: fail }),
  };
}

/** A button that picks the video or a screenshot and gives it to a stuck save, which Pith then reads instead of the link. */
export function AttachFile({ id, className, children }: { id: string; className?: string; children?: ReactNode }) {
  const rec = useRecover();
  const input = useRef<HTMLInputElement>(null);
  return (
    <>
      <button type="button" className={className} disabled={rec.busy} onClick={() => input.current?.click()}>
        {children ?? "Attach the video or a screenshot"}
      </button>
      <input
        ref={input}
        type="file"
        accept="video/*,image/*,text/plain,application/pdf"
        hidden
        aria-label="Attach the video or a screenshot"
        onChange={(e) => {
          const file = e.target.files?.[0];
          e.target.value = "";
          if (file) rec.attach(id, file);
        }}
      />
    </>
  );
}

/** Remove a save that will not work, after a plain confirmation. Notes are never touched: it has none. */
export function RemoveSave({ id, className, children }: { id: string; className?: string; children?: ReactNode }) {
  const rec = useRecover();
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" className={className} disabled={rec.busy} onClick={() => setOpen(true)}>
        {children ?? "Remove"}
      </button>
      <Confirm
        open={open}
        onOpenChange={setOpen}
        title="Remove this save?"
        body="Pith forgets it and stops asking. Nothing in your library changes. You can save the link again later."
        confirmLabel="Remove"
        busy={rec.busy}
        onConfirm={() => rec.remove(id, () => setOpen(false))}
      />
    </>
  );
}

/** One line pointing at the cookie setup, shown only when a login wall stopped the fetch. */
export function LoginHelp({ error, className }: { error: string | null | undefined; className?: string }) {
  if (!needsLogin(error)) return null;
  return (
    <p className={className}>
      Links like this need a login.{" "}
      <a href={COOKIE_HELP} target="_blank" rel="noopener noreferrer" className="underline underline-offset-2">
        Set up a browser session for them
      </a>{" "}
      and Pith can read them next time.
    </p>
  );
}

export function AttentionCard({
  row,
  compact,
}: {
  row: Pick<InboxRow, "id" | "status" | "error" | "what" | "url" | "submitted_at" | "attempts">;
  compact?: boolean;
}) {
  const why = explainError(row.status, row.error);
  const [pasting, setPasting] = useState(false);
  const rec = useRecover();
  const form = useForm<z.infer<typeof Pasted>>({ resolver: zodResolver(Pasted), defaultValues: { text: captionOf(row.error) } });
  const href = safeHref(row.url);
  return (
    <div className="rounded-lg border border-line bg-raise p-3.5">
      <div className="flex flex-wrap items-center gap-2">
        <Chip tone={row.status === "failed" ? "bad" : "warn"}>{row.status === "failed" ? "Failed" : "Needs you"}</Chip>
        <span className="text-[12.5px] text-mut">{when(row.submitted_at)}</span>
        {!!row.attempts && row.attempts > 1 && <span className="text-[12.5px] text-mut">· tried {row.attempts} times</span>}
      </div>
      <p className="mt-1.5 line-clamp-2 font-medium break-all">{row.what}</p>
      <p className="mt-0.5 text-[13.5px] text-soft">
        <span className="font-medium">{why.title}.</span> <span className="text-mut">{compact ? "" : why.detail}</span>
      </p>
      {!compact && <LoginHelp error={row.error} className="mt-1 text-[13px] text-mut" />}
      <div className="mt-3 flex flex-wrap gap-2">
        <Button size="sm" onClick={() => rec.retry(row.id)} disabled={rec.busy}>
          <RotateCcw className="size-3.5" aria-hidden /> Try again
        </Button>
        {why.canPaste && (
          <Button size="sm" variant={pasting ? "ghost" : "secondary"} onClick={() => setPasting((p) => !p)} aria-expanded={pasting}>
            <ClipboardPaste className="size-3.5" aria-hidden /> Paste text instead
          </Button>
        )}
        <AttachFile
          id={row.id}
          className="inline-flex h-7 items-center gap-1.5 rounded-md px-2.5 text-[13px] font-medium text-soft hover:bg-panel hover:text-ink disabled:opacity-50"
        >
          <Paperclip className="size-3.5" aria-hidden /> Attach the video or a screenshot
        </AttachFile>
        {href && (
          <a
            href={href}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex h-7 items-center gap-1.5 rounded-md px-2.5 text-[13px] font-medium text-soft hover:bg-panel hover:text-ink"
          >
            <ExternalLink className="size-3.5" aria-hidden /> Open original
          </a>
        )}
        <RemoveSave
          id={row.id}
          className="inline-flex h-7 items-center gap-1.5 rounded-md px-2.5 text-[13px] font-medium text-soft hover:bg-panel hover:text-ink disabled:opacity-50"
        >
          <Trash2 className="size-3.5" aria-hidden /> Remove
        </RemoveSave>
      </div>
      {pasting && (
        <form
          className="mt-3"
          onSubmit={form.handleSubmit((v) => rec.clarify(row.id, v.text, () => setPasting(false)))}
          aria-label="Paste the content for this item"
        >
          <Textarea
            rows={4}
            aria-label="Text to use instead"
            placeholder="Paste the text of the page or video. It replaces the content Pith could not read."
            {...form.register("text")}
          />
          {form.formState.errors.text && <p className="mt-1 text-[13px] text-bad">{form.formState.errors.text.message}</p>}
          <div className="mt-2 flex justify-end">
            <Button size="sm" variant="primary" type="submit" loading={rec.busy}>
              Use this text
            </Button>
          </div>
        </form>
      )}
    </div>
  );
}

/** One dense line for Home: what failed, why in plain words, and the one-click retry. Paste/inspect live in the Inbox. */
export function AttentionLine({ row }: { row: Pick<InboxRow, "id" | "status" | "error" | "what" | "submitted_at"> }) {
  const why = explainError(row.status, row.error);
  const rec = useRecover();
  return (
    <li className="flex flex-wrap items-center gap-x-3 gap-y-1.5 px-4 py-2.5">
      <Chip tone={row.status === "failed" ? "bad" : "warn"}>{row.status === "failed" ? "Failed" : "Needs you"}</Chip>
      <div className="min-w-0 flex-1 basis-56">
        <p className="truncate font-medium">{row.what}</p>
        <p className="text-[13px] text-mut">{why.title}</p>
      </div>
      <Button size="sm" onClick={() => rec.retry(row.id)} disabled={rec.busy}>
        <RotateCcw className="size-3.5" aria-hidden /> Try again
      </Button>
    </li>
  );
}
