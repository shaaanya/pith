import { useState, type FormEvent } from "react";
import { useToast } from "@/components/toast";
import { Button, Input, Label } from "@/components/ui";
import { useConnectTelegram, usePairingCode, type ChannelStatus } from "@/lib/channels";
import { plural } from "@/lib/format";
import { ChannelCard, Disconnect, reason } from "./settings-channel-card";

export function TelegramCard({ status, running }: { status: ChannelStatus; running: boolean }) {
  const [token, setToken] = useState("");
  const connect = useConnectTelegram();
  const pair = usePairingCode();
  const toast = useToast();
  const fromEnv = status.secret === "env";
  // a saved or environment token can switch the channel on without typing it again
  const ready = token.trim() !== "" || (!status.enabled && status.secret !== null);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!ready) return;
    connect.mutate(token.trim(), {
      onSuccess: (r) => {
        setToken("");
        toast(r.bot ? `Connected to ${r.bot}.` : "Saved. Pith could not check the token with Telegram.");
      },
    });
  };

  return (
    <ChannelCard title="Telegram" status={status}>
      <ol className="mb-3 list-decimal space-y-0.5 pl-5 text-[13.5px] text-soft">
        <li>In Telegram, open a chat with @BotFather and send /newbot.</li>
        <li>Give your bot a name, and a username that ends in “bot”.</li>
        <li>Copy the token @BotFather sends you and paste it here.</li>
        <li>Connect, get a pairing code, and send the code to your bot.</li>
      </ol>
      <form onSubmit={submit} className="space-y-3">
        {fromEnv ? (
          <p className="text-[13.5px] text-mut">The bot token comes from PITH_TELEGRAM_TOKEN.</p>
        ) : (
          <div>
            <Label htmlFor="tg-token" hint={status.secret ? "saved; paste a new one to replace it" : undefined}>
              Bot token
            </Label>
            <Input id="tg-token" type="password" autoComplete="off" spellCheck={false} value={token} onChange={(e) => setToken(e.target.value)} />
          </div>
        )}
        {connect.isError && (
          <p role="alert" className="text-[13.5px] break-words text-bad">
            {reason(connect.error)}
          </p>
        )}
        <div className="flex flex-wrap gap-2">
          {!(fromEnv && status.enabled) && (
            <Button type="submit" variant="primary" disabled={!ready} loading={connect.isPending}>
              {status.enabled ? "Save new token" : "Connect Telegram"}
            </Button>
          )}
          {status.enabled && (
            <>
              <Button loading={pair.isPending} onClick={() => pair.mutate(undefined, { onError: (e) => toast(reason(e), { bad: true }) })}>
                Get a pairing code
              </Button>
              <Disconnect name="telegram" label="Telegram" onDone={pair.reset} />
            </>
          )}
        </div>
      </form>
      {status.enabled && (
        <div role="status" className="mt-3 text-[13.5px]">
          {pair.data && status.pairing_pending ? (
            <>
              <p>Open a private chat with your bot, press Start, and when it asks, send this one-time code:</p>
              <p data-testid="pairing-code" className="my-1 font-mono text-[18px] break-all select-all">
                {pair.data.code}
              </p>
              {!running && <p className="text-mut">The chat is paired once Pith is running with pith run.</p>}
            </>
          ) : (
            <p className="text-mut">{status.paired ? `${plural(status.paired, "chat")} paired.` : "No chat paired yet."}</p>
          )}
        </div>
      )}
    </ChannelCard>
  );
}
