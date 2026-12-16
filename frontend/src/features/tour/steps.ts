/** The first-run tour: one sentence per step. A step with a `target` spotlights `[data-tour="<target>"]`. */
export type Step = { id: string; target?: string; title: string; body: string; needs?: "channels" };

export const STEPS: Step[] = [
  { id: "save", target: "save", title: "Save anything", body: "Paste a link, drop a file or write a note here." },
  { id: "inbox", target: "inbox", title: "Inbox", body: "New saves land here while Pith reads them." },
  { id: "home", target: "home", title: "Home", body: "What you saved shows up here, one calm list." },
  { id: "ask", title: "Ask your saves", body: "Press / to search or ask a question. Pith answers from what you saved." },
  { id: "phone", title: "Save from your phone", body: "Connect Telegram, then share links to the Pith bot.", needs: "channels" },
];
