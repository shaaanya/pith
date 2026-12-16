import { Section } from "@/components/page";
import { useToast } from "@/components/toast";
import { Button, Chip, ErrorState, Skeleton } from "@/components/ui";
import { ApiError } from "@/lib/api";
import { useHostedChannels, useLink, useUnlink, type HostedChannel } from "@/lib/hosted-channels";

const reason = (e: unknown) => (e instanceof ApiError ? e.message : "That did not work.");

function ChannelCard({ c }: { c: HostedChannel }) {
  const link = useLink(c.id);
  const unlink = useUnlink(c.id);
  const toast = useToast();
  return (
    <section aria-label={c.title} className="rounded-xl border border-line bg-raise p-4">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <h3 className="font-medium">{c.title}</h3>
        <Chip tone={c.linked ? "ok" : "neutral"}>{c.linked ? "Linked" : "Not linked"}</Chip>
      </div>
      {!c.available ? (
        <p className="text-[13.5px] text-mut">{c.title} is not available right now. Try again in a few minutes.</p>
      ) : (
        <>
          <p className="mb-3 text-[13.5px] text-soft">
            {c.linked
              ? `Send links, notes, photos and voice notes to ${c.bot} and they appear here.`
              : `Open ${c.bot} on your phone and press Start. Whatever you send it is saved to your Pith, and only yours.`}
          </p>
          <div className="flex flex-wrap gap-2">
            <Button
              variant={c.linked ? "secondary" : "primary"}
              loading={link.isPending}
              onClick={() => link.mutate(undefined, { onError: (e) => toast(reason(e), { bad: true }) })}
            >
              {c.linked ? "Link another chat" : `Link ${c.title}`}
            </Button>
            {c.linked && (
              <Button
                loading={unlink.isPending}
                onClick={() =>
                  unlink.mutate(undefined, {
                    onSuccess: () => toast(`${c.title} unlinked.`),
                    onError: (e) => toast(reason(e), { bad: true }),
                  })
                }
              >
                Unlink
              </Button>
            )}
          </div>
          {link.data && (
            <div role="status" className="mt-3 text-[13.5px]">
              <p>
                <a className="font-medium underline" href={link.data.url} target="_blank" rel="noreferrer">
                  Open {c.title}
                </a>{" "}
                and press Start. The link works once, for 10 minutes.
              </p>
              <p className="mt-1 text-mut">
                On another device, send this code to {c.bot}:{" "}
                <span data-testid="pairing-code" className="font-mono select-all">
                  {link.data.code}
                </span>
              </p>
            </div>
          )}
          <p className="mt-3 text-[13px] text-mut">
            Your account tag is <span className="font-mono">{c.tag}</span>. The bot repeats it when a chat is linked. If it shows a
            different tag, send /stop.
          </p>
        </>
      )}
    </section>
  );
}

/** Where saves come in from, in the hosted app. */
export function HostedChannels() {
  const q = useHostedChannels(true);
  return (
    <div id="channels" className="scroll-mt-4">
      <Section title="Save from your phone" hint="Share a reel, link, note or photo to Pith's Telegram bot. It goes to your account only.">
        {q.isPending ? (
          <Skeleton className="h-32" />
        ) : !q.data ? (
          <ErrorState error={q.error} retry={() => void q.refetch()} />
        ) : (
          <div className="max-w-2xl space-y-4">
            {q.data.channels.map((c) => (
              <ChannelCard key={c.id} c={c} />
            ))}
          </div>
        )}
      </Section>
    </div>
  );
}
