/** Inbound channels in the hosted app: the server holds the bot, you only link your own chat. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { request } from "./api";

const Card = z
  .object({
    id: z.string(),
    title: z.string(),
    available: z.boolean(),
    linked: z.boolean(),
    links: z.number(),
    tag: z.string(),
    bot: z.string(),
  })
  .loose();
export type HostedChannel = z.infer<typeof Card>;

const Overview = z.object({ channels: z.array(Card) }).loose();
const Link = z.object({ url: z.string(), code: z.string(), expires_in: z.number() });

const key = ["hosted-channels"] as const;

export const useHostedChannels = (enabled: boolean) =>
  useQuery({
    queryKey: key,
    enabled,
    queryFn: ({ signal }) => request(Overview, "GET", "/api/channels", undefined, signal),
    refetchInterval: 5000, // linking happens in the other app
  });

export function useLink(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => request(Link, "POST", `/api/channels/${id}/pair`, {}),
    onSuccess: () => qc.invalidateQueries({ queryKey: key }),
  });
}

export function useUnlink(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => request(Card, "DELETE", `/api/channels/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: key }),
  });
}
