/** The Telegram and email channels. Secrets only travel to Pith: no reply ever holds one. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { request } from "./api";

const text = z.string().nullable().optional();
const Status = z
  .object({
    enabled: z.boolean(),
    secret: z.enum(["env", "file"]).nullable(),
    last_ok_at: text,
    last_error: text,
    submitted: z.number(),
    paired: z.number().optional(),
    pairing_pending: z.boolean().optional(),
    host: text,
    user: text,
    folder: text,
  })
  .loose();
export type ChannelStatus = z.infer<typeof Status>;

const Preset = z.object({ label: z.string(), host: z.string(), help: z.string(), folder_help: z.string() }).loose();
const Overview = z
  .object({
    running: z.boolean(),
    presets: z.record(z.string(), Preset),
    channels: z.object({ telegram: Status, imap: Status }),
    bot: text,
  })
  .loose();
export type Channels = z.infer<typeof Overview>;

const Check = z.object({ ok: z.boolean(), message: z.string() });
const Code = z.object({ code: z.string(), link: z.string().optional() });

export type ChannelName = "telegram" | "imap";
export type MailSettings = { host: string; user: string; folder: string; password?: string };

const key = ["channels"] as const;

export const useChannels = () =>
  useQuery({
    queryKey: key,
    queryFn: ({ signal }) => request(Overview, "GET", "/api/channels", undefined, signal),
    refetchInterval: 5000, // pairing and the first check happen outside this page
  });

/** A change that answers with the new overview. `gcTime: 0` drops the typed secret with the mutation. */
function useChange<V>(fn: (v: V) => Promise<Channels>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    gcTime: 0,
    onSuccess: async (data) => {
      await qc.cancelQueries({ queryKey: key });
      qc.setQueryData(key, data);
    },
  });
}

export const useConnectTelegram = () =>
  useChange((token: string) => request(Overview, "POST", "/api/channels/telegram", token ? { token } : {}));
export const useConnectEmail = () => useChange((v: MailSettings) => request(Overview, "POST", "/api/channels/imap", v));
export const useDisconnect = (name: ChannelName) => useChange(() => request(Overview, "DELETE", `/api/channels/${name}`));
export const useTestEmail = () =>
  useMutation({ mutationFn: (v: MailSettings) => request(Check, "POST", "/api/channels/imap/test", v), gcTime: 0 });

export function usePairingCode() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => request(Code, "POST", "/api/channels/telegram/pair", {}),
    onSuccess: () => qc.invalidateQueries({ queryKey: key }),
  });
}
