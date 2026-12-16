import { useEffect, useRef } from "react";
import { useSearchParams } from "react-router";
import { Section } from "@/components/page";
import { ErrorState, Skeleton } from "@/components/ui";
import { useChannels } from "@/lib/channels";
import { useAppState, useCapabilities, useConfig } from "@/lib/queries";
import { HostedChannels } from "./settings-hosted-channels";
import { EmailCard } from "./settings-email";
import { TelegramCard } from "./settings-telegram";

/** Where saves come in from: Telegram and email set up here, plus the drop folder and share endpoint. */
export function ChannelsSection() {
  const { hosted } = useCapabilities();
  return hosted ? <HostedChannels /> : <LocalChannels />;
}

function LocalChannels() {
  const q = useChannels();
  const capture = useAppState().data?.capture;
  const config = useConfig();
  const [params] = useSearchParams();
  const anchor = useRef<HTMLDivElement>(null);
  // wait until everything above and inside has its real height, then land here
  const land = params.get("show") === "channels" && !config.isPending && !q.isPending;
  useEffect(() => {
    if (!land) return;
    anchor.current?.scrollIntoView();
    anchor.current?.querySelector("h2")?.focus({ preventScroll: true });
  }, [land]);

  return (
    <div id="channels" ref={anchor} className="scroll-mt-4">
      <Section
        title="Telegram and email"
        hint="Send saves to Pith from your phone or your mailbox. You use your own bot and your own app password."
      >
        {q.data && !q.data.running && (
          <p className="mb-4 max-w-2xl rounded-lg border border-line bg-panel px-4 py-3 text-[13.5px]">
            Telegram and email are checked only while Pith runs in full. Start Pith with <code className="font-mono">pith run</code>. What
            you save here takes effect then.
          </p>
        )}
        {q.isPending ? (
          <Skeleton className="h-40" />
        ) : !q.data ? (
          <ErrorState error={q.error} retry={() => void q.refetch()} />
        ) : (
          <div className="max-w-2xl space-y-4">
            <TelegramCard status={q.data.channels.telegram} running={q.data.running} />
            <EmailCard data={q.data} />
          </div>
        )}
        <dl className="mt-6 grid max-w-xl grid-cols-[7rem_minmax(0,1fr)] gap-x-4 gap-y-2 text-[13.5px] sm:grid-cols-[9rem_minmax(0,1fr)]">
          <dt className="text-mut">Drop folder</dt>
          <dd className="font-mono text-[12.5px] break-all whitespace-pre-line">
            {capture ? (capture.watch.length ? capture.watch.join("\n") : "none") : "…"}
          </dd>
          <dt className="text-mut">Share endpoint</dt>
          <dd className="font-mono text-[12.5px] break-all">{capture ? `http://${capture.http}` : "…"}</dd>
          <dt className="text-mut">This page</dt>
          <dd>
            Paste, drop or attach anywhere. Press <kbd className="rounded border border-line px-1 font-sans text-[11px]">n</kbd>.
          </dd>
        </dl>
        <p className="mt-2 text-[13px] text-mut">
          The drop folder and share endpoint are set in the config file; restart Pith after changing them.
        </p>
      </Section>
    </div>
  );
}
