import { ChevronLeft, ChevronRight } from "lucide-react";
import { useState } from "react";
import { Confirm, Modal } from "@/components/overlay";
import { useToast } from "@/components/toast";
import { Button } from "@/components/ui";
import { ApiError, blobUrl } from "@/lib/api";
import { useRemoveStill } from "@/lib/queries";
import type { ItemDetail, Still } from "@/lib/schemas";

const clock = (t: number) => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, "0")}`;

/** Pictures kept from a video: one that recalls it, and the ordered steps on request. Open one for full size. */
export function Stills({ item }: { item: ItemDetail }) {
  const stills = item.stills;
  const [at, setAt] = useState<number | null>(null);
  const [confirm, setConfirm] = useState(false);
  const remove = useRemoveStill(item.id);
  const toast = useToast();
  if (stills.length === 0) return null;
  const steps = stills.length > 1 || stills[0]?.kind === "step";
  const open: Still | null = at === null ? null : (stills[Math.min(at, stills.length - 1)] ?? null);
  const label = (s: Still, i: number) => s.caption || (steps ? `Step ${i + 1}` : "Picture from the video");

  const thumb = (s: Still, i: number, inStrip: boolean) => (
    <li key={`${inStrip}${s.id}`}>
      <button type="button" onClick={() => setAt(i)} aria-label={`${label(s, i)}, at ${clock(s.t)}. Open full size`}>
        <img src={blobUrl(s.blob_sha256)} alt="" loading="lazy" />
        {steps && inStrip && <span className="n">{i + 1}</span>}
        {steps && inStrip && s.caption && <span className="cap">{s.caption}</span>}
      </button>
    </li>
  );

  return (
    <section className="stills" aria-label={steps ? "Pictures from the video" : "Picture from the video"}>
      <ol className="cover">{thumb(stills[0]!, 0, false)}</ol>
      {steps && (
        <details>
          <summary>Show the other {stills.length - 1} pictures, in order</summary>
          <ol className="steps">{stills.slice(1).map((s, i) => thumb(s, i + 1, true))}</ol>
        </details>
      )}
      {stills.some((s) => s.origin === "ai") && <p className="note">Picture names are an AI reading of the video, not checked.</p>}
      <Modal
        open={open !== null && !confirm}
        onOpenChange={(o) => !o && setAt(null)}
        title={open ? label(open, at ?? 0) : "Picture"}
        description={open ? `${steps ? `Step ${(at ?? 0) + 1} of ${stills.length}, ` : ""}at ${clock(open.t)} in the video` : undefined}
        className="still-view"
      >
        {open && (
          <>
            <img src={blobUrl(open.blob_sha256)} alt={label(open, at ?? 0)} />
            <div className="still-actions">
              {steps && (
                <>
                  <Button variant="ghost" size="sm" disabled={(at ?? 0) === 0} onClick={() => setAt((at ?? 0) - 1)}>
                    <ChevronLeft className="size-4" /> Previous
                  </Button>
                  <Button variant="ghost" size="sm" disabled={(at ?? 0) >= stills.length - 1} onClick={() => setAt((at ?? 0) + 1)}>
                    Next <ChevronRight className="size-4" />
                  </Button>
                </>
              )}
              <Button variant="ghost" size="sm" className="ml-auto" onClick={() => setConfirm(true)}>
                Remove picture
              </Button>
            </div>
          </>
        )}
      </Modal>
      <Confirm
        open={confirm}
        onOpenChange={setConfirm}
        title="Remove this picture?"
        body="It is deleted from your library. The note stays, and Reading it again will not bring this picture back."
        confirmLabel="Remove"
        busy={remove.isPending}
        onConfirm={() =>
          open &&
          remove.mutate(open.id, {
            onSuccess: () => (setConfirm(false), setAt(null), toast("Picture removed.")),
            onError: (e) => toast(e instanceof ApiError ? e.message : "Could not remove it.", { bad: true }),
          })
        }
      />
    </section>
  );
}
