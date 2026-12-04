/**
 * The signed-in editor's socket to `crdt-ws`'s `/ws/system` (Phase 2 Step 2.17,
 * `lae.crdt.system`): a read-only channel of JSON messages `{type, payload}`. Today one type,
 * `maintenance`, with `{maintenance_mode, maintenance_banner}`: sent when the socket joins and
 * whenever an administrator changes either setting. The hook keeps the latest state; a closed
 * socket reconnects with a growing delay (at most a minute), except after `4401
 * unauthenticated`.
 */
import { useEffect, useState } from "react";

/** The state the `maintenance` message carries. */
export interface MaintenanceStatus {
  maintenanceMode: boolean;
  /** Language tag → text; empty: no notice. */
  banner: Readonly<Record<string, string>>;
}

/** Close code after which the channel does not reconnect (the session is gone). */
export const CLOSE_UNAUTHENTICATED = 4401;

const FIRST_DELAY_MS = 1000;
const MAX_DELAY_MS = 60_000;

/** `ws(s)://<host>/ws/system` of the page's origin (the Vite proxy sends `/ws/` to `crdt-ws`). */
export function systemUrl(location: Pick<Location, "protocol" | "host"> = globalThis.location) {
  return `${location.protocol === "https:" ? "wss:" : "ws:"}//${location.host}/ws/system`;
}

/** The maintenance status in a message, or `null` when the message is something else. */
export function parseMaintenance(data: unknown): MaintenanceStatus | null {
  if (typeof data !== "string") {
    return null;
  }
  let message: unknown;
  try {
    message = JSON.parse(data);
  } catch {
    return null;
  }
  if (typeof message !== "object" || message === null) {
    return null;
  }
  const { type, payload } = message as { type?: unknown; payload?: unknown };
  if (type !== "maintenance" || typeof payload !== "object" || payload === null) {
    return null;
  }
  const { maintenance_mode: mode, maintenance_banner: banner } = payload as {
    maintenance_mode?: unknown;
    maintenance_banner?: unknown;
  };
  const texts: Record<string, string> = {};
  if (typeof banner === "object" && banner !== null) {
    for (const [tag, text] of Object.entries(banner)) {
      if (typeof text === "string" && text.trim() !== "") {
        texts[tag] = text;
      }
    }
  }
  return { maintenanceMode: mode === true, banner: texts };
}

/**
 * The banner's text in `language`: the exact tag, then its primary language, then English,
 * then any; `null` without a banner.
 */
export function bannerText(
  banner: Readonly<Record<string, string>>,
  language: string,
): string | null {
  const tags = Object.keys(banner);
  if (tags.length === 0) {
    return null;
  }
  const lower = (tag: string) => tag.toLowerCase();
  const primary = lower(language).split("-")[0] ?? "";
  const found =
    tags.find((tag) => lower(tag) === lower(language)) ??
    tags.find((tag) => lower(tag) === primary) ??
    tags.find((tag) => lower(tag).split("-")[0] === primary) ??
    tags.find((tag) => lower(tag) === "en") ??
    tags[0];
  return found === undefined ? null : (banner[found] ?? null);
}

export interface SystemChannelOptions {
  /** Connect only while true (a signed-in user). */
  enabled: boolean;
  /** Tests: the socket URL and implementation. */
  url?: string;
  WebSocketImpl?: typeof WebSocket;
}

/** The latest maintenance status from `/ws/system`, or `null` until the first message. */
export function useSystemChannel({
  enabled,
  url,
  WebSocketImpl,
}: SystemChannelOptions): MaintenanceStatus | null {
  const [status, setStatus] = useState<MaintenanceStatus | null>(null);

  useEffect(() => {
    if (!enabled) {
      return undefined;
    }
    const Impl = WebSocketImpl ?? globalThis.WebSocket;
    if (typeof Impl !== "function") {
      return undefined;
    }
    let socket: WebSocket | null = null;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let delay = FIRST_DELAY_MS;
    let stopped = false;

    const connect = () => {
      socket = new Impl(url ?? systemUrl());
      socket.onopen = () => {
        delay = FIRST_DELAY_MS;
      };
      socket.onmessage = (event: MessageEvent) => {
        const parsed = parseMaintenance(event.data);
        if (parsed !== null) {
          setStatus(parsed);
        }
      };
      socket.onclose = (event: CloseEvent) => {
        socket = null;
        if (stopped || event.code === CLOSE_UNAUTHENTICATED) {
          return;
        }
        timer = setTimeout(connect, delay);
        delay = Math.min(delay * 2, MAX_DELAY_MS);
      };
    };
    connect();
    return () => {
      stopped = true;
      clearTimeout(timer);
      socket?.close();
    };
  }, [enabled, url, WebSocketImpl]);

  return enabled ? status : null;
}
