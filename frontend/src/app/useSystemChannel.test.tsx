import { act, cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Suspense } from "react";
import { I18nextProvider } from "react-i18next";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createI18n, DEFAULT_LANGUAGE } from "../i18n/index.ts";
import { stubLocaleFetch } from "../i18n/testing.ts";
import { MaintenanceNotice } from "./MaintenanceNotice.tsx";
import {
  bannerText,
  CLOSE_UNAUTHENTICATED,
  parseMaintenance,
  systemUrl,
  useSystemChannel,
} from "./useSystemChannel.ts";

/** A WebSocket the test drives as the server. */
class FakeSocket {
  static instances: FakeSocket[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: unknown }) => void) | null = null;
  onclose: ((event: { code: number }) => void) | null = null;
  closed = false;
  readonly url: string;

  constructor(url: string) {
    this.url = url;
    FakeSocket.instances.push(this);
  }

  close(): void {
    this.closed = true;
  }

  send(message: unknown): void {
    this.onmessage?.({ data: JSON.stringify(message) });
  }
}

const Impl = FakeSocket as unknown as typeof WebSocket;

function message(mode: boolean, banner: Record<string, string> = {}) {
  return { type: "maintenance", payload: { maintenance_mode: mode, maintenance_banner: banner } };
}

function Harness({ enabled = true }: { enabled?: boolean }) {
  const status = useSystemChannel({
    enabled,
    url: "ws://example.test/ws/system",
    WebSocketImpl: Impl,
  });
  return <MaintenanceNotice status={status} />;
}

function renderHarness(enabled = true) {
  stubLocaleFetch();
  return render(
    <I18nextProvider i18n={createI18n(DEFAULT_LANGUAGE)}>
      <Suspense fallback={null}>
        <Harness enabled={enabled} />
      </Suspense>
    </I18nextProvider>,
  );
}

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  FakeSocket.instances = [];
});

describe("parsing", () => {
  it("reads the maintenance message and nothing else", () => {
    expect(parseMaintenance(JSON.stringify(message(true, { en: "Back at 2" })))).toEqual({
      maintenanceMode: true,
      banner: { en: "Back at 2" },
    });
    expect(parseMaintenance(JSON.stringify(message(false, { en: "  ", fr: 3 } as never)))).toEqual({
      maintenanceMode: false,
      banner: {},
    });
    expect(parseMaintenance("not json")).toBeNull();
    expect(parseMaintenance(JSON.stringify({ type: "other", payload: {} }))).toBeNull();
    expect(parseMaintenance(new ArrayBuffer(2))).toBeNull();
  });

  it("picks the banner's language", () => {
    const banner = { en: "Soon", fr: "Bientôt", "pt-BR": "Em breve" };
    expect(bannerText(banner, "fr")).toBe("Bientôt");
    expect(bannerText(banner, "fr-CA")).toBe("Bientôt");
    expect(bannerText(banner, "pt")).toBe("Em breve");
    expect(bannerText(banner, "de")).toBe("Soon");
    expect(bannerText({ nl: "Straks" }, "de")).toBe("Straks");
    expect(bannerText({}, "en")).toBeNull();
  });

  it("builds the URL of the page's origin", () => {
    expect(systemUrl({ protocol: "https:", host: "lae.example" })).toBe(
      "wss://lae.example/ws/system",
    );
    expect(systemUrl({ protocol: "http:", host: "localhost:5173" })).toBe(
      "ws://localhost:5173/ws/system",
    );
  });
});

describe("the channel and the notice", () => {
  /** Wait until the notice's strings loaded and the channel opened its sockets. */
  async function sockets(count: number) {
    await vi.waitFor(() => expect(FakeSocket.instances).toHaveLength(count));
  }

  it("shows the banner and the maintenance state as they arrive", async () => {
    renderHarness();
    await sockets(1);
    const [socket] = FakeSocket.instances;
    expect(socket?.url).toBe("ws://example.test/ws/system");
    act(() => socket?.send(message(false)));
    expect(screen.queryByTestId("maintenance-notice")).toBeNull();
    act(() => socket?.send(message(false, { en: "Maintenance tonight at 22:00" })));
    expect(await screen.findByText("Maintenance tonight at 22:00")).toBeTruthy();
    act(() => socket?.send(message(true, { en: "Back at 23:00" })));
    expect(await screen.findByText(/publishing and editing are paused/)).toBeTruthy();
    expect(screen.getByText("Back at 23:00")).toBeTruthy();

    await userEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByTestId("maintenance-notice")).toBeNull();
    // A different notice is shown again.
    act(() => socket?.send(message(true, { en: "Back at midnight" })));
    expect(await screen.findByText("Back at midnight")).toBeTruthy();
  });

  it("reconnects after a close, but not after 4401", async () => {
    renderHarness();
    await sockets(1);
    vi.useFakeTimers();
    act(() => FakeSocket.instances[0]?.onclose?.({ code: 1006 }));
    expect(FakeSocket.instances).toHaveLength(1);
    act(() => vi.advanceTimersByTime(1000));
    expect(FakeSocket.instances).toHaveLength(2);
    act(() => FakeSocket.instances[1]?.onclose?.({ code: CLOSE_UNAUTHENTICATED }));
    act(() => vi.advanceTimersByTime(120_000));
    expect(FakeSocket.instances).toHaveLength(2);
  });

  it("does not connect when disabled, and closes on unmount", async () => {
    renderHarness(false);
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(FakeSocket.instances).toHaveLength(0);
    cleanup();
    renderHarness(true);
    await sockets(1);
    const [socket] = FakeSocket.instances;
    cleanup();
    expect(socket?.closed).toBe(true);
  });
});
