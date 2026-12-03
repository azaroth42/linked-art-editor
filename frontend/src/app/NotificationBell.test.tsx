import { QueryClient } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Suspense } from "react";
import { I18nextProvider } from "react-i18next";
import { createMemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Notification } from "../api/hooks/collab.ts";
import { EDITOR, type Routes, stubFetch } from "../api/testing.ts";
import { createI18n, DEFAULT_LANGUAGE } from "../i18n/index.ts";
import { App } from "./App.tsx";
import { notificationLink } from "./NotificationBell.tsx";
import { routes } from "./routes.tsx";

const RECORD = "0192f0c1-7b1e-7c3a-9d2e-5a1b2c3d4e5f";
const THREAD = "0192f0c1-7b1e-7c3a-9d2e-5a1b2c3d4e60";
const ADA = "0192f0c1-7b1e-7c3a-9d2e-5a1b2c3d4e61";

const MENTION: Notification = {
  id: 7,
  event_type: "mention",
  payload: { actor_id: ADA, record_id: RECORD, thread_id: THREAD, comment_id: THREAD },
  read_at: null,
  created_at: new Date().toISOString(),
};
const PUBLISHED: Notification = {
  id: 6,
  event_type: "record_published",
  payload: { actor_id: ADA, record_id: RECORD, version: 3 },
  read_at: new Date().toISOString(),
  created_at: new Date().toISOString(),
};

const NOTHING_FOUND = { q: "", page: 1, page_size: 20, total: 0, results: [], facets: [] };

function renderApp(api: Routes) {
  const requests = stubFetch({
    "GET /auth/me": () => Response.json(EDITOR),
    "GET /api/search": () => Response.json(NOTHING_FOUND),
    "GET /api/users/names": () => Response.json({ [ADA]: "Ada" }),
    ...api,
  });
  const router = createMemoryRouter(routes, { initialEntries: ["/search"] });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <I18nextProvider i18n={createI18n(DEFAULT_LANGUAGE)}>
      <Suspense fallback={null}>
        <App router={router} queryClient={queryClient} />
      </Suspense>
    </I18nextProvider>,
  );
  return { requests, router };
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("NotificationBell", () => {
  it("shows the unread count and the notifications, and marks one read", async () => {
    const user = userEvent.setup();
    let read = false;
    const { requests } = renderApp({
      "GET /api/notifications": () =>
        Response.json({
          items: [read ? { ...MENTION, read_at: new Date().toISOString() } : MENTION, PUBLISHED],
          unread: read ? 0 : 1,
        }),
      [`POST /api/notifications/${String(MENTION.id)}/read`]: () => {
        read = true;
        return Response.json({ ...MENTION, read_at: new Date().toISOString() });
      },
    });
    const bell = await screen.findByRole("button", { name: /Notifications\s*1 unread/ });
    expect(bell.getAttribute("aria-expanded")).toBe("false");
    await user.click(bell);
    expect(bell.getAttribute("aria-expanded")).toBe("true");
    const list = screen.getByTestId("notification-list");
    expect(await within(list).findByText("Ada mentioned you in a comment.")).toBeTruthy();
    expect(within(list).getByText("Ada published version 3 of a record you follow.")).toBeTruthy();
    const links = within(list).getAllByRole("link", { name: "Open" });
    expect(links[0]?.getAttribute("href")).toBe(`/edit/${RECORD}#thread-${THREAD}`);
    // Only the unread one can be marked read.
    const mark = within(list).getAllByRole("button", { name: "Mark read" });
    expect(mark).toHaveLength(1);
    await user.click(mark[0] as HTMLElement);
    await waitFor(() =>
      expect(
        requests.some(
          (request) =>
            request.method === "POST" &&
            request.url.endsWith(`/api/notifications/${String(MENTION.id)}/read`),
        ),
      ).toBe(true),
    );
    await waitFor(() => expect(screen.queryByTestId("notification-count")).toBeNull());
  });

  it("says when there is nothing", async () => {
    const user = userEvent.setup();
    renderApp({ "GET /api/notifications": () => Response.json({ items: [], unread: 0 }) });
    await user.click(await screen.findByRole("button", { name: "Notifications" }));
    expect(await screen.findByText("No notifications yet.")).toBeTruthy();
  });
});

describe("notificationLink", () => {
  it("leads to the record, the merge target, or nowhere", () => {
    expect(notificationLink(PUBLISHED)).toBe(`/edit/${RECORD}`);
    expect(notificationLink({ ...PUBLISHED, event_type: "record_deleted" })).toBeNull();
    expect(
      notificationLink({
        ...PUBLISHED,
        event_type: "record_merged",
        payload: { record_id: RECORD, target_id: THREAD },
      }),
    ).toBe(`/edit/${THREAD}`);
    expect(
      notificationLink({ ...PUBLISHED, event_type: "batch_committed", payload: { written: 2 } }),
    ).toBeNull();
  });
});
