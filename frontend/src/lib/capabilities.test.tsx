import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useCapabilities } from "./queries";

const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={new QueryClient()}>{children}</QueryClientProvider>;

afterEach(() => vi.unstubAllGlobals());

function answer(body: unknown, status = 200) {
  vi.stubGlobal(
    "fetch",
    vi.fn(() => Promise.resolve(new Response(JSON.stringify(body), { status }))),
  );
}

describe("useCapabilities", () => {
  it("shows everything until the server answers", () => {
    answer({});
    const { result } = renderHook(() => useCapabilities(), { wrapper });
    expect(result.current.shows("channels")).toBe(true);
    expect(result.current.ai.paused).toBe(false);
  });

  it("hides what the server turns off and carries the AI banner", async () => {
    answer({
      hosted: true,
      demo: false,
      features: { channels: false, models: true, tasks: true, privacy: true, data: true },
      ai: { paused: true, message: "AI is resting.", quota: { used: 2, limit: 5 } },
    });
    const { result } = renderHook(() => useCapabilities(), { wrapper });
    await waitFor(() => expect(result.current.hosted).toBe(true));
    expect(result.current.shows("channels")).toBe(false);
    expect(result.current.shows("models")).toBe(true);
    expect(result.current.ai).toEqual({ paused: true, message: "AI is resting.", quota: { used: 2, limit: 5 } });
  });

  it("keeps media on unless the server turns it off", async () => {
    answer({
      hosted: true,
      demo: false,
      features: { channels: true, models: true, tasks: true, privacy: true, data: true, media: false },
      ai: { paused: false, message: null, quota: null },
    });
    const { result } = renderHook(() => useCapabilities(), { wrapper });
    expect(result.current.shows("media")).toBe(true);
    await waitFor(() => expect(result.current.shows("media")).toBe(false));
  });

  it("falls back to the local defaults when the request fails", async () => {
    answer({ error: "nope" }, 500);
    const { result } = renderHook(() => useCapabilities(), { wrapper });
    await new Promise((r) => setTimeout(r, 50));
    expect(result.current.shows("channels")).toBe(true);
    expect(result.current.hosted).toBe(false);
  });
});
