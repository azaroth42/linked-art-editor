import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch } from "../api/testing.ts";
import { RETRY_MS, useRecognisedConcepts } from "./useRecognisedConcepts.ts";

const LOCAL = "https://data.test/id/1";
const ENGLISH = "http://vocab.getty.edu/aat/300388277";
const PATH = "GET /api/vocab/recognised-concepts";

function render(client = new QueryClient()) {
  return renderHook(() => useRecognisedConcepts(), {
    wrapper: ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
}

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("useRecognisedConcepts", () => {
  it("gives what the server knows, and asks again when a record opens", async () => {
    let named = [ENGLISH];
    stubFetch({ [PATH]: () => Response.json({ known: { [LOCAL]: named } }) });
    const client = new QueryClient();
    const first = render(client);
    expect(first.result.current.settled).toBe(false);
    await waitFor(() => {
      expect(first.result.current.settled).toBe(true);
    });
    expect(first.result.current.known(LOCAL)).toEqual([ENGLISH]);
    expect(first.result.current.known("https://data.test/id/2")).toEqual([]);
    first.unmount();

    named = [];
    const second = render(client);
    // The answer from before is used until the new one is there.
    expect(second.result.current).toMatchObject({ settled: true });
    expect(second.result.current.known(LOCAL)).toEqual([ENGLISH]);
    await waitFor(() => {
      expect(second.result.current.known(LOCAL)).toEqual([]);
    });
  });

  it("lets the editor go on after a failure and repeats the request", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let broken = true;
    stubFetch({
      [PATH]: () =>
        broken
          ? new Response(null, { status: 503 })
          : Response.json({ known: { [LOCAL]: [ENGLISH] } }),
    });
    const { result } = render();
    await waitFor(() => {
      expect(result.current.settled).toBe(true);
    });
    expect(result.current.known(LOCAL)).toEqual([]);

    broken = false;
    await vi.advanceTimersByTimeAsync(RETRY_MS);
    await waitFor(() => {
      expect(result.current.known(LOCAL)).toEqual([ENGLISH]);
    });
  });
});
