import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { MemoryRouter, useLocation, useSearchParams } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Ask } from "./ask";

const QUESTION = "how long do I bake sourdough";
const passage = { n: 1, title: "Sourdough basics", text: "bake for 40 minutes", item_id: "i1", note_id: "n1" };
const retrieved = { type: "retrieved", question: QUESTION, mode: "retrieval-only", retrieved: [passage] };
const answer = {
  ...retrieved,
  type: "answer",
  mode: "answer",
  interpretation: "Bake for 40 minutes [1].",
  citations: [1],
  generated_by: "local:t",
};

const lines = (...events: object[]) => events.map((e) => JSON.stringify(e)).join("\n") + "\n";
let asks: Array<Record<string, unknown>> = [];
let askReply: () => Response = () => new Response(lines(retrieved, answer));

function server() {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      const json = (b: unknown) => Promise.resolve(new Response(JSON.stringify(b)));
      if (url.endsWith("/api/ask")) {
        asks.push(JSON.parse(String(init?.body)));
        return Promise.resolve(askReply());
      }
      if (url.includes("/api/shelves")) return json({ shelves: [{ id: "recipes", name: "Recipes" }] });
      if (url.includes("/api/desk")) return json({ revision: 1, groups: [] });
      if (url.includes("/api/topics")) return json([{ name: "bread", n: 2 }]);
      return Promise.resolve(new Response("{}", { status: 404 }));
    }),
  );
}

function Harness() {
  const [params, setParams] = useSearchParams();
  const [text, setText] = useState("");
  const loc = useLocation();
  return (
    <>
      <p data-testid="url">{loc.search}</p>
      <Ask text={text} setText={setText} params={params} setParams={setParams} />
    </>
  );
}
const mount = (url = "/search?mode=ask") =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[url]}>
        <Harness />
      </MemoryRouter>
    </QueryClientProvider>,
  );
const url = () => screen.getByTestId("url").textContent ?? "";

beforeEach(() => {
  asks = [];
  askReply = () => new Response(lines(retrieved, answer));
  localStorage.clear();
  sessionStorage.clear();
  server();
});
afterEach(() => vi.unstubAllGlobals());

describe("Ask scope", () => {
  it("always says where it looks, and Narrow opens native pickers", async () => {
    mount();
    expect(screen.getByRole("status")).toHaveTextContent("Looking in: Everything.");
    await userEvent.click(screen.getByText("Narrow"));
    expect(screen.getByLabelText("Shelf")).toBeVisible();
    expect(screen.getByLabelText("Since")).toHaveAttribute("type", "date");
  });

  it("choosing a shelf updates the sentence and address but sends nothing; Widen clears it", async () => {
    mount();
    await userEvent.click(screen.getByText("Narrow"));
    await waitFor(() => expect(screen.getByRole("option", { name: "Recipes" })).toBeInTheDocument());
    await userEvent.selectOptions(screen.getByLabelText("Shelf"), "recipes");
    expect(url()).toContain("shelf=recipes");
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Looking in: Recipes shelf."));
    expect(asks).toHaveLength(0);
    await userEvent.click(screen.getByRole("button", { name: "Widen to everything" }));
    expect(url()).not.toContain("shelf");
    expect(screen.getByRole("status")).toHaveTextContent("Looking in: Everything.");
    expect(asks).toHaveLength(0);
  });

  it("an unavailable shelf is explained, never widened, and blocks the question until the user chooses", async () => {
    mount("/search?mode=ask&shelf=gone");
    expect(await screen.findByText("That shelf no longer exists.")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("a shelf that is not available");
    await userEvent.type(screen.getByRole("searchbox"), QUESTION);
    expect(screen.getByRole("button", { name: "Ask" })).toBeDisabled();
    expect(asks).toHaveLength(0);
    expect(screen.getByRole("button", { name: "Choose another scope" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Widen to everything" }));
    expect(url()).not.toContain("shelf");
    expect(asks).toHaveLength(0);
  });

  it("a note that cannot be found blocks asking instead of widening", async () => {
    mount("/search?mode=ask&ids=abc");
    await userEvent.type(screen.getByRole("searchbox"), QUESTION);
    await waitFor(() => expect(screen.getByRole("button", { name: "Ask" })).toBeDisabled());
  });
});

describe("Ask request and storage", () => {
  it("sends scope only when set, and keeps the question out of the address and storage", async () => {
    mount("/search?mode=ask&shelf=recipes&kind=note");
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Recipes shelf"));
    await userEvent.type(screen.getByRole("searchbox"), `${QUESTION}{Enter}`);
    await screen.findByRole("heading", { name: /Written by local:t/ });
    expect(asks).toEqual([{ q: QUESTION, scope: { shelves: ["recipes"], kind: "note" } }]);
    expect(url()).not.toContain("sourdough");
    expect(url()).not.toContain("q=");
    const stored = JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage });
    expect(stored).not.toMatch(/sourdough|Bake for 40/);
    expect(localStorage.getItem("pith.recent")).toBeNull();
  });

  it("has no scope key at all when nothing is narrowed", async () => {
    mount();
    await userEvent.type(screen.getByRole("searchbox"), `${QUESTION}{Enter}`);
    await screen.findByRole("heading", { name: /Written by local:t/ });
    expect(asks).toEqual([{ q: QUESTION }]);
  });

  it("keeps the passages when the answer fails after they arrived", async () => {
    askReply = () => new Response(lines(retrieved, { type: "error", message: "Pith could not finish this answer." }));
    mount();
    await userEvent.type(screen.getByRole("searchbox"), `${QUESTION}{Enter}`);
    expect(await screen.findByText("The answer could not be written. These are the passages.")).toBeInTheDocument();
    expect(screen.getAllByText("bake for 40 minutes").length).toBeGreaterThan(0);
    expect(screen.getByText("From your saves")).toBeInTheDocument();
  });

  it("keeps the passages when the stream ends without an answer", async () => {
    askReply = () => new Response(lines(retrieved));
    mount();
    await userEvent.type(screen.getByRole("searchbox"), `${QUESTION}{Enter}`);
    expect(await screen.findByText("The answer could not be written. These are the passages.")).toBeInTheDocument();
    expect(screen.getAllByText("bake for 40 minutes").length).toBeGreaterThan(0);
  });

  it("a server that rejects the scope shows the scope problem, not a generic error", async () => {
    askReply = () => new Response(JSON.stringify({ error: "not found" }), { status: 404 });
    mount("/search?mode=ask&shelf=recipes");
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Recipes shelf"));
    await userEvent.type(screen.getByRole("searchbox"), `${QUESTION}{Enter}`);
    expect(await screen.findByText("Part of that scope is no longer available.")).toBeInTheDocument();
    expect(asks).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Choose another scope" })).toBeInTheDocument();
  });
});
