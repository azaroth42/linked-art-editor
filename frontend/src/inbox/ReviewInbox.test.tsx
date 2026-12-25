import { QueryClient } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Suspense } from "react";
import { I18nextProvider } from "react-i18next";
import { createMemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { DraftSummary } from "../api/hooks/collab.ts";
import { EDITOR, type Routes, stubFetch } from "../api/testing.ts";
import { App } from "../app/App.tsx";
import { routes } from "../app/routes.tsx";
import { createI18n, DEFAULT_LANGUAGE } from "../i18n/index.ts";

const CLEAN = "0192f0c1-7b1e-7c3a-9d2e-5a1b2c3d4e5f";
const BROKEN = "0192f0c1-7b1e-7c3a-9d2e-5a1b2c3d4e60";

function draft(id: string, label: string, extra: Partial<DraftSummary> = {}): DraftSummary {
  return {
    record_id: id,
    uri: `https://data.example.org/${id}`,
    type: "HumanMadeObject",
    label,
    version: 1,
    draft_epoch: 2,
    base_version: 1,
    created_by: EDITOR.id,
    contributors: [{ id: EDITOR.id, display_name: "Ada", kind: "human" }],
    last_activity_at: "2026-12-01T10:00:00Z",
    expires_at: "2026-12-06T10:00:00Z",
    validation: null,
    ...extra,
  };
}

const DRAFTS = [
  draft(CLEAN, "Clean vase", {
    validation: {
      status: "ok",
      violations: 0,
      warnings: 0,
      code: null,
      checked_at: "2026-12-01T10:01:00Z",
    },
  }),
  draft(BROKEN, "Broken vase", {
    validation: {
      status: "violations",
      violations: 2,
      warnings: 1,
      code: null,
      checked_at: "2026-12-01T10:01:00Z",
    },
  }),
  draft("0192f0c1-7b1e-7c3a-9d2e-5a1b2c3d4e61", "Fresh vase"),
];

function renderInbox(api: Routes, me: Record<string, unknown> = EDITOR) {
  const requests = stubFetch({
    "GET /auth/me": () => Response.json(me),
    "GET /api/notifications": () => Response.json({ items: [], unread: 0 }),
    ...api,
  });
  const router = createMemoryRouter(routes, { initialEntries: ["/inbox"] });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <I18nextProvider i18n={createI18n(DEFAULT_LANGUAGE)}>
      <Suspense fallback={null}>
        <App router={router} queryClient={queryClient} />
      </Suspense>
    </I18nextProvider>,
  );
  return requests;
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("ReviewInbox", () => {
  it("lists the drafts with their validation and filters them", async () => {
    const user = userEvent.setup();
    const requests = renderInbox({ "GET /api/drafts": () => Response.json(DRAFTS) });
    expect(await screen.findByRole("heading", { level: 1, name: "Review Inbox" })).toBeTruthy();
    const table = await screen.findByTestId("inbox-table");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((row) => within(row).getByRole("rowheader").textContent)).toEqual([
      "Clean vaseHuman-Made Object",
      "Broken vaseHuman-Made Object",
      "Fresh vaseHuman-Made Object",
    ]);
    expect(within(rows[0] as HTMLElement).getByText("Passes")).toBeTruthy();
    expect(within(rows[1] as HTMLElement).getByText("2 violations")).toBeTruthy();
    expect(
      within(rows[2] as HTMLElement).getByText("Not checked since the last edit"),
    ).toBeTruthy();
    expect(
      within(rows[0] as HTMLElement)
        .getByRole("link", { name: "Inspect & Publish" })
        .getAttribute("href"),
    ).toBe(`/edit/${CLEAN}`);

    await user.selectOptions(screen.getByLabelText("Contributors"), "AI agents");
    await user.click(screen.getByRole("checkbox", { name: "Violations" }));
    await user.click(screen.getByRole("checkbox", { name: "Not checked yet" }));
    await user.type(screen.getByLabelText("Expires within (hours)"), "24");
    await user.click(screen.getByRole("button", { name: "Apply filters" }));
    await waitFor(() =>
      expect(requests.filter((r) => r.url.includes("/api/drafts?"))).toHaveLength(1),
    );
    const filtered = new URL(
      requests.find((r) => r.url.includes("/api/drafts?"))?.url ?? "http://x/",
    );
    expect(filtered.searchParams.get("contributor")).toBe("agent");
    expect(filtered.searchParams.getAll("validation")).toEqual(["violations", "unchecked"]);
    expect(filtered.searchParams.get("expires_within")).toBe("24");
  });

  it("extends a draft", async () => {
    const user = userEvent.setup();
    const requests = renderInbox({
      "GET /api/drafts": () => Response.json(DRAFTS),
      [`POST /api/records/${CLEAN}/draft/extend`]: () => Response.json(DRAFTS[0]),
    });
    const table = await screen.findByTestId("inbox-table");
    const row = within(table).getAllByRole("row")[1] as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "Extend" }));
    await waitFor(() =>
      expect(requests.some((r) => r.url.endsWith(`/api/records/${CLEAN}/draft/extend`))).toBe(true),
    );
  });

  it("is for Editors only", async () => {
    const collaborator = { ...EDITOR, roles: ["Collaborator"], permissions: ["edit_draft"] };
    const requests = renderInbox({}, collaborator);
    expect(await screen.findByRole("heading", { level: 1 })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Review Inbox" })).toBeNull();
    expect(requests.some((r) => r.url.includes("/api/drafts"))).toBe(false);
  });
});
