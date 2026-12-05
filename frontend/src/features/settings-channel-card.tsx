/** What the Telegram and email cards share: the frame, the plain-words status and disconnecting. */
import { useId, type ReactNode } from "react";
import { useToast } from "@/components/toast";
import { Button, Chip } from "@/components/ui";
import { ApiError } from "@/lib/api";
import { useDisconnect, type ChannelName, type ChannelStatus } from "@/lib/channels";
import { plural, when } from "@/lib/format";

export const reason = (e: unknown) => (e instanceof ApiError ? e.message : "That did not work.");

export function ChannelCard({ title, status, children }: { title: string; status: ChannelStatus; children: ReactNode }) {
  const id = useId();
  return (
    <section aria-labelledby={id} className="rounded-xl border border-line bg-raise p-4">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <h3 id={id} className="font-medium">
          {title}
        </h3>
        <Chip tone={status.enabled ? "ok" : "neutral"}>{status.enabled ? "Connected" : "Not connected"}</Chip>
      </div>
      {status.enabled && (
        <div className="mb-3 text-[13.5px] break-words text-mut">
          {status.last_ok_at && (
            <p>
              Last checked {when(status.last_ok_at)}. {plural(status.submitted, "item")} received.
            </p>
          )}
          {status.last_error && <p>The last check did not go through: {status.last_error}</p>}
        </div>
      )}
      {children}
    </section>
  );
}

export function Disconnect({ name, label, onDone }: { name: ChannelName; label: string; onDone?: () => void }) {
  const off = useDisconnect(name);
  const toast = useToast();
  return (
    <Button
      variant="ghost"
      loading={off.isPending}
      onClick={() =>
        off.mutate(undefined, {
          onSuccess: () => {
            onDone?.();
            toast("Disconnected.");
          },
          onError: (e) => toast(reason(e), { bad: true }),
        })
      }
    >
      Disconnect {label}
    </Button>
  );
}
