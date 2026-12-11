import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";
import { AnswerCard } from "./answer";
import * as S from "@/lib/schemas";

const base = {
  question: "q",
  mode: "answer",
  retrieved: [
    { n: 1, title: "Sourdough basics", text: "hydration of about 70 percent", locator: null, item_id: "i1", note_id: "n1" },
    {
      n: 2,
      title: "Weekend bread",
      text: "oven at 230 C for 40 minutes",
      locator: "12:40",
      item_id: "i2",
      note_id: "n2",
      origin: "vision_description",
      origin_label: "an AI description of the image or frame",
    },
  ],
  citations: [1, 2],
  interpretation: "Dough needs about 70% water, a verified score of 100% [1]. The oven should be 230 C [2]. Bake for 40 minutes [2].",
  generated_by: "local:test",
  verification: [
    { text: "Dough needs about 70% water, a verified score of 100%.", cites: [1], status: "mechanically matched" },
    { text: "The oven should be 230 C.", cites: [2], status: "unverified" },
    { text: "Bake for 40 minutes.", cites: [2], status: "unverified" },
  ],
};
const parse = (o: object) => S.Answer.parse(o);
const show = (o: object, extra: { scopeLine?: string | null; onWiden?: () => void } = {}) =>
  render(
    <MemoryRouter>
      <AnswerCard a={parse(o)} scopeLine={extra.scopeLine ?? null} onWiden={extra.onWiden} />
    </MemoryRouter>,
  );

describe("AnswerCard", () => {
  it("labels the AI wording above the answer and links each [n] to its passage", () => {
    show(base);
    expect(screen.getByRole("heading", { name: "Written by local:test from the passages below." })).toBeInTheDocument();
    expect(screen.getAllByLabelText("Source 2").length).toBeGreaterThan(0);
    expect(screen.getByText("From your saves")).toBeInTheDocument();
  });

  it("shows one muted note for adjacent unverified sentences with the same source, none for the matched one", () => {
    show(base);
    expect(screen.getAllByText(/check (this|these) against/)).toHaveLength(1);
    expect(screen.getByText("check these against [2]")).toBeInTheDocument();
  });

  it("keeps the words of the answer as written", () => {
    show(base);
    expect(screen.getByText(/a verified score of 100%/)).toBeInTheDocument();
  });

  it("adds no score, percent, badge or verified label of its own", () => {
    const { container } = show({
      ...base,
      support: 0.93,
      verification: base.verification.map((v) => ({ ...v, status: "mechanically matched" })),
    });
    const own = [...container.querySelectorAll(".lab, .note, .chk, .link, summary, h3, .cite")].map((e) => e.textContent ?? "");
    expect(own.join(" | ")).not.toMatch(/verified|matched|confidence|score|%|0\.93/i);
    expect(screen.queryByText(/check (this|these)/)).toBeNull();
  });

  it("opens the full passage under show source and words an AI description as one, not a quote", () => {
    show(base);
    const row = document.getElementById("excerpt-2") as HTMLElement;
    expect(within(row).getByText("show source")).toBeInTheDocument();
    expect(within(row).getByText("From an AI description of the image or frame")).toBeInTheDocument();
    expect(within(document.getElementById("excerpt-1") as HTMLElement).queryByText(/^In |^From /)).toBeNull();
  });

  it("renders a response that has none of the new fields", () => {
    show({ question: "q", mode: "answer", retrieved: [], interpretation: "Plain [1].", citations: [1] });
    expect(screen.getByText(/Plain/)).toBeInTheDocument();
    expect(screen.queryByText(/check this/)).toBeNull();
  });

  it("abstained: shows the server message, closest passages, no cited marks, and Widen only when asked", () => {
    const onWiden = vi.fn();
    show(
      {
        ...base,
        mode: "retrieval-only",
        interpretation: null,
        abstained: true,
        citations: [1],
        message: "Nothing in your notes clearly answers this. These are the closest passages Pith found.",
      },
      { onWiden },
    );
    expect(screen.getByText(/Nothing in your notes clearly answers this/)).toBeInTheDocument();
    expect(screen.getByText("Closest passages")).toBeInTheDocument();
    expect(screen.queryByText(/cited/)).toBeNull();
    expect(screen.queryByLabelText("Source 1")).toBeNull();
    screen.getByRole("button", { name: "Widen to everything" }).click();
    expect(onWiden).toHaveBeenCalled();
  });

  it("abstained without a narrow scope offers no Widen", () => {
    show({ ...base, mode: "retrieval-only", interpretation: null, abstained: true, message: "Nothing clear." });
    expect(screen.queryByRole("button", { name: "Widen to everything" })).toBeNull();
  });

  it("retrieval-only keeps the passages and points to model settings", () => {
    show({
      ...base,
      mode: "retrieval-only",
      interpretation: null,
      citations: [],
      message: "all answer backends failed; showing excerpts only",
    });
    expect(screen.getByText("No answer was written.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Model settings" })).toHaveAttribute("href", "/settings");
    expect(screen.getByText("From your saves")).toBeInTheDocument();
  });

  it("an empty narrow search says nothing matched and offers Widen", () => {
    show(
      { ...base, mode: "retrieval-only", interpretation: null, retrieved: [], citations: [], message: "no matching excerpts found" },
      { onWiden: () => {} },
    );
    expect(screen.getByText("Nothing in your notes matched this question.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Widen to everything" })).toBeInTheDocument();
  });

  it("repeats its own scope line and names a remote backend only when the server reported one", () => {
    show({ ...base, egress: ["openai"] }, { scopeLine: "Looking in: Recipes shelf." });
    expect(screen.getByText("Looking in: Recipes shelf.")).toBeInTheDocument();
    expect(screen.getByText("Sent to openai.")).toBeInTheDocument();
  });

  it("hides the server's count of uncited sentences once each has its own note", () => {
    show({ ...base, warnings: ["2 answer sentence(s) carry no citation", "m: generation failed (X: y)"] });
    expect(screen.queryByText(/carry no citation/)).toBeNull();
    expect(screen.getByText(/generation failed/)).toBeInTheDocument();
  });

  it.each([
    ["no_model", "No answer was written.", "Model settings"],
    ["remote_blocked", "No answer was written: models that run in the cloud are turned off.", "Privacy settings"],
    ["model_failed", "The model could not write an answer.", "Model settings"],
    ["declined", "The model found no answer in these passages.", null],
    ["ungrounded", "The model's reply did not cite your notes, so Pith did not use it.", null],
  ])("names why no answer was written: %s", (reason, lead, link) => {
    show({ ...base, mode: "retrieval-only", interpretation: null, citations: [], verification: [], reason, message: "detail" });
    expect(screen.getByText(lead)).toBeInTheDocument();
    if (link) expect(screen.getByRole("link", { name: link })).toHaveAttribute("href", "/settings");
    else expect(screen.queryByRole("link", { name: /settings/i })).toBeNull();
  });
});
