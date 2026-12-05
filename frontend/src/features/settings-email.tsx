import { useState, type FormEvent } from "react";
import { useToast } from "@/components/toast";
import { Button, Input, Label, Select } from "@/components/ui";
import { useConnectEmail, useTestEmail, type Channels, type MailSettings } from "@/lib/channels";
import { ChannelCard, Disconnect, reason } from "./settings-channel-card";

export function EmailCard({ data }: { data: Channels }) {
  const status = data.channels.imap;
  const { presets } = data;
  const [provider, setProvider] = useState(() =>
    status.host ? (Object.keys(presets).find((k) => presets[k]?.host === status.host) ?? "other") : "gmail",
  );
  const [host, setHost] = useState(() => status.host ?? presets[provider]?.host ?? "");
  const [user, setUser] = useState(status.user ?? "");
  const [password, setPassword] = useState("");
  const [folder, setFolder] = useState(status.folder ?? "Pith");
  const test = useTestEmail();
  const save = useConnectEmail();
  const toast = useToast();
  const preset = presets[provider];

  const values: MailSettings = { host: host.trim(), user: user.trim(), folder: folder.trim(), ...(password ? { password } : {}) };
  // Pith reuses a saved password only for the same server and address
  const reusable = status.secret !== null && values.host === status.host && values.user === status.user;
  const ready = Boolean(values.host && values.user && values.folder && (password || reusable));
  /** An earlier result or error says nothing about the values now in the form. */
  const edit = (set: (v: string) => void) => (v: string) => {
    set(v);
    test.reset();
    save.reset();
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!ready) return;
    test.reset();
    save.mutate(values, {
      onSuccess: () => {
        setPassword("");
        toast("Email settings saved.");
      },
    });
  };

  const field = (id: string, label: string, value: string, set: (v: string) => void, extra: object = {}, hint?: string) => (
    <div>
      <Label htmlFor={id} hint={hint}>
        {label}
      </Label>
      <Input id={id} autoComplete="off" spellCheck={false} value={value} onChange={(e) => edit(set)(e.target.value)} {...extra} />
    </div>
  );

  return (
    <ChannelCard title="Email" status={status}>
      <p className="mb-3 text-[13.5px] text-soft">
        Pith reads one folder of your mailbox and changes nothing in it. Move or label a message into that folder to save it.
      </p>
      <form onSubmit={submit} className="space-y-3">
        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <Label htmlFor="mail-provider">Mail provider</Label>
            <Select
              id="mail-provider"
              value={provider}
              onChange={(e) => {
                setProvider(e.target.value);
                edit(setHost)(presets[e.target.value]?.host ?? "");
              }}
            >
              {Object.entries(presets).map(([k, p]) => (
                <option key={k} value={k}>
                  {p.label}
                </option>
              ))}
            </Select>
          </div>
          {field("mail-host", "Mail server", host, setHost, { readOnly: provider !== "other" })}
          {field("mail-user", "Email address", user, setUser, { inputMode: "email" })}
          {status.secret === "env" ? (
            <p className="self-end text-[13.5px] text-mut">The app password comes from PITH_IMAP_PASSWORD.</p>
          ) : (
            field("mail-password", "App password", password, setPassword, { type: "password" }, reusable ? "leave empty to keep it" : undefined)
          )}
          {field("mail-folder", "Folder", folder, setFolder)}
        </div>
        <p className="text-[13.5px] text-mut">
          {preset?.folder_help} Use an app password, not your usual password.{" "}
          {preset?.help && (
            <a className="text-acc underline" href={preset.help} target="_blank" rel="noreferrer">
              How to make an app password
            </a>
          )}
        </p>
        <p role="status" className={`text-[13.5px] break-words ${test.data?.ok ? "text-ok" : "text-soft"}`}>
          {test.data?.message}
        </p>
        {(test.isError || save.isError) && (
          <p role="alert" className="text-[13.5px] break-words text-bad">
            {reason(test.error ?? save.error)}
          </p>
        )}
        <div className="flex flex-wrap gap-2">
          <Button disabled={!ready} loading={test.isPending} onClick={() => test.mutate(values)}>
            Test connection
          </Button>
          <Button type="submit" variant="primary" disabled={!ready} loading={save.isPending}>
            Save email
          </Button>
          {status.enabled && <Disconnect name="imap" label="email" onDone={() => edit(setPassword)("")} />}
        </div>
      </form>
    </ChannelCard>
  );
}
