import { useEffect, useRef } from "react";
import { Button } from "@/components/ui";
import { useHostedChannels, useLink } from "@/lib/hosted-channels";
import { useAppState } from "@/lib/queries";

/** Hosted Telegram setup in three calm screens: open the link, wait for the phone, send a test. */
export function TelegramGuide() {
  const channels = useHostedChannels(true);
  const link = useLink("telegram");
  const state = useAppState();
  const card = channels.data?.channels.find((c) => c.id === "telegram");
  const saves = Object.values(state.data?.counts ?? {}).reduce((a, b) => a + b, 0);
  const asked = useRef(false);
  const base = useRef<number | null>(null);

  useEffect(() => {
    if (card?.available && !card.linked && !asked.current) {
      asked.current = true;
      link.mutate();
    }
  }, [card, link]);
  if (card?.linked && base.current === null && state.data) base.current = saves;

  if (!card) return <p className="text-[13.5px] text-mut">Checking Telegram…</p>;
  if (!card.available) return <p>Telegram is not available right now. Try again from Settings in a few minutes.</p>;
  if (card.linked && base.current !== null && saves > base.current)
    return <p role="status">It arrived. Share anything to {card.bot} and it lands in your Inbox.</p>;
  if (card.linked)
    return <p role="status">Connected. Now share any link to {card.bot} from Telegram. This card tells you when it arrives.</p>;
  return (
    <div className="space-y-2 text-[13.5px]">
      <p>On your phone, tap the button, then press Start in Telegram.</p>
      {link.data ? (
        <>
          <a href={link.data.url} target="_blank" rel="noreferrer">
            <Button variant="primary">Open Telegram</Button>
          </a>
          <p className="text-mut">
            On a computer? Send this code to {card.bot}:{" "}
            <span data-testid="tour-code" className="font-mono select-all">
              {link.data.code}
            </span>
          </p>
        </>
      ) : (
        <p className="text-mut">{link.isError ? "Could not get a link. Try again in Settings." : "Getting your link…"}</p>
      )}
      <p role="status" className="text-mut">
        Waiting for your phone…
      </p>
    </div>
  );
}
