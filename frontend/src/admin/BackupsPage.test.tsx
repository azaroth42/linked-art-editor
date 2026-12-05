import { QueryClient } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Suspense } from "react";
import { I18nextProvider } from "react-i18next";
import { createMemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { BackupJob } from "../api/hooks/backups.ts";
import { EDITOR, errorResponse, type Routes, stubFetch } from "../api/testing.ts";
import { App } from "../app/App.tsx";
import { routes } from "../app/routes.tsx";
import { createI18n, DEFAULT_LANGUAGE } from "../i18n/index.ts";

const BACKUP_ADMIN = { ...EDITOR, roles: ["System Admin"], permissions: ["manage_backups"] };

function job(id: string, extra: Partial<BackupJob> = {}): BackupJob {
  return {
    id,
    kind: "scheduled",
    status: "succeeded",
    created_at: "2026-12-06T01:00:00Z",
    started_at: "2026-12-06T01:00:01Z",
    finished_at: "2026-12-06T01:05:00Z",
    location: "repo1:lae/20261206-010000F",
    checksum: "sha256:0123456789abcdef",
    reason: null,
    details: {
      trigger: "schedule",
      requested_type: "full",
      backup_type: "full",
      label: "20261206-010000F",
      records: 1234,
    },
    ...extra,
  };
}

const JOBS = [
  job("0193a000-0000-7000-8000-000000000002", {
    kind: "verify",
    location: null,
    checksum: null,
    reason: "weekly check",
    details: {
      trigger: "request",
      label: "20261206-010000F",
      restored_records: 1234,
      expected_records: 1234,
      records_match: true,
      revision_matches: true,
      cleanup: "removed",
    },
  }),
  job("0193a000-0000-7000-8000-000000000001"),
  job("0193a000-0000-7000-8000-000000000003", {
    kind: "on_demand",
    status: "failed",
    location: null,
    checksum: null,
    reason: "before the upgrade",
    details: { trigger: "request", requested_type: "incr", error: "backup_failed" },
  }),
];

function renderPage(api: Routes, me: Record<string, unknown> = BACKUP_ADMIN, configured = true) {
  const requests = stubFetch({
    "GET /auth/me": () => Response.json(me),
    "GET /api/notifications": () => Response.json({ items: [], unread: 0 }),
    "GET /api/admin/backups": () => Response.json({ configured, running_here: false, jobs: JOBS }),
    ...api,
  });
  const router = createMemoryRouter(routes, { initialEntries: ["/admin/backups"] });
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

describe("BackupsPage", () => {
  it("lists backups and restore checks with their results", async () => {
    renderPage({});
    expect(await screen.findByRole("heading", { level: 1, name: "Backups" })).toBeTruthy();
    const table = await screen.findByTestId("backup-jobs");
    const check = within(table).getByTestId(`backup-job-${JOBS[0]?.id ?? ""}`);
    expect(check.textContent).toContain("Restore check");
    expect(check.textContent).toContain(
      "1,234 records restored, as many as when the backup ended (1,234)",
    );
    expect(check.textContent).toContain("Scratch database removed");
    const scheduled = within(table).getByTestId(`backup-job-${JOBS[1]?.id ?? ""}`);
    expect(scheduled.textContent).toContain("Scheduled backup");
    expect(scheduled.textContent).toContain("Full");
    expect(scheduled.textContent).toContain("1,234 records when the backup ended");
    expect(scheduled.textContent).toContain("sha256:0123456789abcdef");
    expect(scheduled.textContent).toContain("On schedule");
    const failed = within(table).getByTestId(`backup-job-${JOBS[2]?.id ?? ""}`);
    expect(within(failed).getByTestId("backup-status").textContent).toBe("Failed");
    expect(failed.textContent).toContain("pgBackRest could not take the backup; see the log.");
    expect(failed.textContent).toContain("before the upgrade");
    expect(screen.getByRole("navigation", { name: "Main" }).textContent).toContain("Backups");
  });

  it("starts a backup with a reason and a type", async () => {
    const user = userEvent.setup();
    const requests = renderPage({
      "POST /api/admin/backups": () =>
        Response.json(job("0193a000-0000-7000-8000-000000000009", { status: "queued" }), {
          status: 202,
        }),
    });
    const form = await screen.findByRole("form", { name: "Back up now" });
    await user.click(within(form).getByRole("button", { name: "Start backup" }));
    expect(within(form).getByRole("alert").textContent).toBe("Give a reason.");
    expect(requests.some((request) => request.method === "POST")).toBe(false);
    await user.type(within(form).getByLabelText("Reason"), "before the upgrade");
    await user.selectOptions(within(form).getByLabelText("Backup type"), "full");
    await user.click(within(form).getByRole("button", { name: "Start backup" }));
    expect(
      await within(form).findByText(
        "The backup has started. Its progress appears in the table below.",
      ),
    ).toBeTruthy();
    const post = requests.find((request) => request.method === "POST");
    expect(await post?.json()).toEqual({ reason: "before the upgrade", type: "full" });
  });

  it("shows the code's message when a run is already in progress", async () => {
    const user = userEvent.setup();
    renderPage({
      "POST /api/admin/backups/verify": () =>
        errorResponse(409, "LAE-OPS-012", "/api/admin/backups/verify"),
    });
    const form = await screen.findByRole("form", { name: "Check the newest backup" });
    await user.type(within(form).getByLabelText("Reason"), "weekly check");
    await user.click(within(form).getByRole("button", { name: "Restore and check" }));
    expect(
      await within(form).findByText(
        "A backup or a restore check is already running. Wait for it to finish, then try again.",
      ),
    ).toBeTruthy();
  });

  it("shows a job's log on request", async () => {
    const user = userEvent.setup();
    const id = JOBS[1]?.id ?? "";
    renderPage({
      [`GET /api/admin/backups/${id}`]: () =>
        Response.json({
          ...JOBS[1],
          log: "P00 INFO: backup command end: completed successfully\n",
        }),
    });
    const row = await screen.findByTestId(`backup-job-${id}`);
    const show = within(row).getByRole("button", { name: "Show log" });
    expect(show.getAttribute("aria-expanded")).toBe("false");
    await user.click(show);
    expect(show.getAttribute("aria-expanded")).toBe("true");
    await waitFor(() => {
      expect(screen.getByTestId("backup-log").textContent).toContain("completed successfully");
    });
  });

  it("says when backups are not configured and offers no request", async () => {
    renderPage({}, BACKUP_ADMIN, false);
    expect(await screen.findByTestId("backups-not-configured")).toBeTruthy();
    const button = screen.getByRole("button", { name: "Start backup" }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
  });

  it("is forbidden without manage_backups", async () => {
    const requests = renderPage({}, { ...EDITOR, permissions: ["manage_system"] });
    expect(await screen.findByRole("heading", { level: 1 })).toBeTruthy();
    expect(screen.queryByTestId("backup-jobs")).toBeNull();
    expect(requests.some((request) => request.url.includes("/api/admin/backups"))).toBe(false);
  });
});
