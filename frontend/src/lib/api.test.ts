import { afterEach, describe, expect, it, vi } from "vitest";
import { z } from "zod";
import { ApiError, stream } from "./api";

const Ev = z.object({ type: z.string(), n: z.number().optional() });

function reply(chunks: string[], init: ResponseInit = { status: 200 }) {
  const enc = new TextEncoder();
  const body = new ReadableStream<Uint8Array>({
    start(c) {
      chunks.forEach((x) => c.enqueue(enc.encode(x)));
      c.close();
    },
  });
  vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response(body, init))));
}

afterEach(() => vi.unstubAllGlobals());

describe("stream", () => {
  it("emits one checked event per line, even when lines split across chunks", async () => {
    reply(['{"type":"retrieved","n":1}\n{"ty', 'pe":"answer","n":2}\n', "\n"]);
    const seen: Array<z.infer<typeof Ev>> = [];
    await stream(Ev, "/api/ask", { q: "x" }, (e) => seen.push(e));
    expect(seen).toEqual([
      { type: "retrieved", n: 1 },
      { type: "answer", n: 2 },
    ]);
    const init = vi.mocked(fetch).mock.calls[0]?.[1];
    expect((init?.headers as Record<string, string>).Accept).toBe("application/x-ndjson");
  });

  it("rejects a line that breaks the contract", async () => {
    reply(['{"type":"retrieved","n":"one"}\n']);
    vi.spyOn(console, "error").mockImplementation(() => {});
    await expect(stream(Ev, "/api/ask", {}, () => {})).rejects.toBeInstanceOf(ApiError);
  });

  it("turns a plain JSON error reply into an ApiError with its message", async () => {
    reply(['{"error":"q must be a non-empty string"}'], { status: 400 });
    await expect(stream(Ev, "/api/ask", {}, () => {})).rejects.toMatchObject({ status: 400, message: "q must be a non-empty string" });
  });
});
