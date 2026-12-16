import { useEffect, useRef } from "react";
import { useChannels, usePairingCode } from "@/lib/channels";
import { Button } from "@/components/ui";

/** Hosted Telegram setup in three calm screens: open the link, wait for the phone, send a test. */
export function TelegramGuide() {
  const q = useChannels();
  const pair = usePairingCode();
  const status = q.data?.channels.telegram;
  const paired = (status?.paired ?? 0) > 0;
  const base = useRef<number | null>(null);
  const asked = useRef(false);

  useEffect(() => {
    if (status && !paired && !asked.current) {
      asked.current = true;
      pair.mutate();
    }
  }, [status, paired, pair]);
  if (paired && base.current === null) base.current = status?.submitted ?? 0;
  const arrived = paired && (status?.submitted ?? 0) > (base.current ?? 0);

  if (!status) return <p className="text-[13.5px] text-mut">Checking Telegram…</p>;
  if (arrived) return <p role="status">It arrived. Share anything to the bot and it lands in your Inbox.</p>;
  if (paired)
    return (
      <p role="status">
        Connected. Now share any link to {q.data?.bot ?? "the Pith bot"} from Telegram. This card moves on when it arrives.
      </p>
    );
  const { code, link } = pair.data ?? {};
  return (
    <div className="space-y-2 text-[13.5px]">
      <p>On your phone, tap the button, then press Start in Telegram.</p>
      {link ? (
        <a href={link} target="_blank" rel="noreferrer">
          <Button variant="primary">Open Telegram</Button>
        </a>
      ) : null}
      {code ? (
        <p className="text-mut">
          On a computer? Send this code to the bot:{" "}
          <span data-testid="tour-code" className="font-mono select-all">
            {code}
          </span>
        </p>
      ) : (
        <p className="text-mut">{pair.isError ? "Could not get a code. Try again in Settings." : "Getting your link…"}</p>
      )}
      <p role="status" className="text-mut">
        Waiting for your phone…
      </p>
    </div>
  );
}
