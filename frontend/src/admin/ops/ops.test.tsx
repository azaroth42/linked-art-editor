import { QueryClient } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Suspense } from "react";
import { I18nextProvider } from "react-i18next";
import { createMemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { AdminHealth, QLeverAdmin, Setting } from "../../api/hooks/ops.ts";
import { EDITOR, errorResponse, type Routes, stubFetch } from "../../api/testing.ts";
import { App } from "../../app/App.tsx";
import { routes } from "../../app/routes.tsx";
import { createI18n, DEFAULT_LANGUAGE } from "../../i18n/index.ts";

const ADMIN = {
  id: "0190a3b2-7c4d-7e8f-9a0b-1c2d3e4f5a6c",
  display_name: "admin@example.org",
  roles: ["System Admin"],
  permissions: ["manage_system", "manage_users"],
};

const RECORD = "0192f0c1-7b1e-7c3a-9d2e-5a1b2c3d4e5f";

function health(overrides: Partial<AdminHealth> = {}): AdminHealth {
  return {
    checked_at: "2026-12-04T10:00:00Z",
    postgres: { status: "ok", seconds: 0.002 },
    qlever: { status: "ok", seconds: 0.01, delta_triples: 900_000, rebuild_threshold: 1_000_000 },
    sync: {
      status: "degraded",
      pending: 3,
      failed: 2,
      open_failed: 1,
      lag_seconds: 4.2,
      failed_events: [
        {
          id: 41,
          kind: "publish",
          record_id: RECORD,
          from_version: 1,
          to_version: 2,
          attempts: 5,
          created_at: "2026-12-04T09:00:00Z",
          processed_at: "2026-12-04T09:05:00Z",
          last_error: "LAE-SYNC-003",
          catch_up: false,
          skipped: false,
          latest: true,
        },
        {
          id: 12,
          kind: "delete",
          record_id: RECORD,
          from_version: 1,
          to_version: 1,
          attempts: 5,
          created_at: "2026-12-01T09:00:00Z",
          processed_at: null,
          last_error: null,
          catch_up: true,
          skipped: false,
          latest: false,
        },
      ],
    },
    rooms: {
      status: "ok",
      rooms: [
        {
          record_id: RECORD,
          draft_epoch: 0,
          base_version: 2,
          connections: 2,
          contributors: [],
          idle_seconds: 30,
        },
      ],
      system_sockets: 5,
    },
    daemons: [
      {
        name: "reap_drafts",
        last_run: "2026-12-04T09:00:00Z",
        last_status: "ok",
        duration: 1.5,
        last_error: null,
        result: null,
        next_run: "2026-12-04T10:00:00Z",
        running_here: false,
      },
    ],
    maintenance: { maintenance_mode: false, publishes_in_flight: 0 },
    ...overrides,
  };
}

function setting(key: string, value: unknown, version = 0): Setting {
  return {
    key,
    value,
    version,
    default: value,
    updated_by: null,
    updated_at: version === 0 ? null : "2026-12-04T09:00:00Z",
  };
}

const SETTINGS: Setting[] = [
  setting("draft_ttl_days", 30),
  setting("qlever_rebuild_threshold", 1_000_000),
  setting("sparql_public_timeout_s", 30),
  setting("sparql_public_rate_limit", 60),
  setting("egress_allow", []),
  setting("egress_deny", ["internal.example"], 2),
  setting("maintenance_mode", false),
  setting("maintenance_banner", {}),
];

/** A `/ws/system` socket that stays silent. */
class QuietSocket {
  onopen = null;
  onmessage = null;
  onclose = null;
  close(): void {}
}

function renderAt(path: string, api: Routes, user: object = ADMIN) {
  vi.stubGlobal("WebSocket", QuietSocket);
  const requests = stubFetch({ "GET /auth/me": () => Response.json(user), ...api });
  const router = createMemoryRouter(routes, { initialEntries: [path] });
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

describe("HealthDashboard", () => {
  it("shows every panel", async () => {
    renderAt("/admin/health", { "GET /api/admin/health": () => Response.json(health()) });
    expect(await screen.findByRole("heading", { level: 1, name: "System health" })).toBeTruthy();
    await screen.findByRole("heading", { level: 2, name: "PostgreSQL" });
    for (const name of ["PostgreSQL", "QLever", "Sync worker", "Rooms", "Background jobs"]) {
      expect(screen.getByRole("heading", { level: 2, name })).toBeTruthy();
    }
    expect(screen.getByText(/Delta triples: 900,000 of 1,000,000/)).toBeTruthy();
    expect(screen.getByText(/Pending: 3. Dead letters: 2 \(1 open\)/)).toBeTruthy();
    expect(
      screen.getByText(/1 open drafts, 2 editor connections, 5 notice connections/),
    ).toBeTruthy();
    expect(screen.getByText("Off: publishing and editing are open.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Health" })).toBeTruthy();
  });

  it("warns when the delta reaches the rebuild threshold", async () => {
    const over = health({
      qlever: {
        status: "ok",
        seconds: 0.01,
        delta_triples: 1_200_000,
        rebuild_threshold: 1_000_000,
      },
    });
    renderAt("/admin/health", { "GET /api/admin/health": () => Response.json(over) });
    expect(await screen.findByText(/plan an index rebuild/)).toBeTruthy();
  });

  it("retries and skips a dead letter; a healed one offers neither", async () => {
    const requests = renderAt("/admin/health", {
      "GET /api/admin/health": () => Response.json(health()),
      "POST /api/admin/outbox/41/retry": () =>
        Response.json({ retried: 41, event_id: 99, kind: "publish", version: 2 }),
      "POST /api/admin/outbox/41/skip": () =>
        errorResponse(409, "LAE-OPS-006", "/api/admin/outbox/41/skip", {
          id: 41,
          status: "done",
        }),
    });
    const table = await screen.findByRole("table", { name: "Dead letters" });
    const [, open, healed] = within(table).getAllByRole("row");
    expect(within(healed as HTMLElement).getByText("Healed by a later event")).toBeTruthy();
    for (const name of ["Retry", "Skip"]) {
      expect(
        (within(healed as HTMLElement).getByRole("button", { name }) as HTMLButtonElement).disabled,
      ).toBe(true);
    }
    await userEvent.click(within(open as HTMLElement).getByRole("button", { name: "Retry" }));
    await waitFor(() =>
      expect(requests.some((r) => r.url.endsWith("/api/admin/outbox/41/retry"))).toBe(true),
    );
    await userEvent.click(within(open as HTMLElement).getByRole("button", { name: "Skip" }));
    expect(await screen.findByText("Sync event 41 has not failed (it is done).")).toBeTruthy();
  });

  it("runs a job now", async () => {
    const requests = renderAt("/admin/health", {
      "GET /api/admin/health": () => Response.json(health()),
      "POST /api/admin/daemons/reap_drafts/run": () =>
        Response.json({ name: "reap_drafts", started: true }, { status: 202 }),
    });
    await userEvent.click(await screen.findByRole("button", { name: "Run now" }));
    expect(await screen.findByText("Started.")).toBeTruthy();
    expect(requests.filter((r) => r.method === "POST").map((r) => new URL(r.url).pathname)).toEqual(
      ["/api/admin/daemons/reap_drafts/run"],
    );
  });

  it("shows maintenance mode with the publishes in flight", async () => {
    const on = health({ maintenance: { maintenance_mode: true, publishes_in_flight: 2 } });
    renderAt("/admin/health", { "GET /api/admin/health": () => Response.json(on) });
    expect(
      await screen.findByText(/2 publishes that started before are still running/),
    ).toBeTruthy();
  });

  it("is forbidden without manage_system", async () => {
    renderAt("/admin/health", {}, EDITOR);
    expect(await screen.findByRole("heading", { name: "Not allowed" })).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Health" })).toBeNull();
  });
});

const ACTIVE: NonNullable<QLeverAdmin["active"]> = {
  generation: 3,
  url: "http://localhost:7012/",
  update_url: "http://localhost:7012/",
  name: "lae-r20261204T100000000000Z",
  port: 7012,
  dir: "/srv/qlever/r20261204T100000000000Z",
  managed: true,
  built_through: 120,
  snapshot_at: "2026-12-04T10:00:00Z",
  context_version: 1,
  expander_version: 1,
  rebuild_id: "0193a0b0-0000-7000-8000-000000000001",
  swapped_at: "2026-12-04T11:00:00Z",
};

function qleverAdmin(overrides: Partial<QLeverAdmin> = {}): QLeverAdmin {
  return {
    active: ACTIVE,
    active_error: null,
    previous: {
      ...ACTIVE,
      generation: 2,
      url: "http://localhost:7011/",
      update_url: "http://localhost:7011/",
      port: 7011,
      rollback_watermark: 110,
      rollback_watermark_time: null,
      rollback_bootstrap: {},
      sidecars: [],
      stop_after: "2026-12-04T11:10:00Z",
      stopped_at: null,
    },
    current: null,
    recent: [
      {
        at: "2026-12-03T11:00:00Z",
        rebuild: {
          id: "0193a0b0-0000-7000-8000-000000000000",
          phase: "failed",
          trigger: "threshold",
          error: { code: "LAE-QLEVER-013", params: { free: 10, needed: 20 } },
        },
        build: null,
        output_tail: null,
      },
    ],
    ...overrides,
  };
}

describe("Index rebuilds panel", () => {
  it("shows the indexes and the last rebuilds, and requests a rebuild", async () => {
    const requests = renderAt("/admin/health", {
      "GET /api/admin/health": () => Response.json(health()),
      "GET /api/admin/qlever": () => Response.json(qleverAdmin()),
      "POST /api/admin/qlever/rebuild": () => Response.json({}, { status: 202 }),
    });
    const panel = (await screen.findByRole("heading", { level: 2, name: "Index rebuilds" }))
      .parentElement?.parentElement as HTMLElement;
    expect(
      await within(panel).findByText(/Active index: generation 3, http:\/\/localhost:7012\//),
    ).toBeTruthy();
    expect(within(panel).getByText(/a rollback is possible until then/)).toBeTruthy();
    const table = within(panel).getByRole("table", { name: "Last rebuilds" });
    expect(
      within(table).getByText(
        "Not enough disk space for the new search index (10 bytes free, 20 needed).",
      ),
    ).toBeTruthy();
    await userEvent.type(within(panel).getByLabelText("Reason (optional)"), "new export");
    await userEvent.click(within(panel).getByRole("button", { name: "Rebuild now" }));
    expect(await within(panel).findByText(/the scheduler starts it/)).toBeTruthy();
    const posted = requests.find((r) => r.method === "POST");
    expect(new URL(posted?.url ?? "").pathname).toBe("/api/admin/qlever/rebuild");
    expect(await posted?.clone().json()).toEqual({ reason: "new export" });
  });

  it("rolls back while the previous index serves; not while a rebuild runs", async () => {
    const requests = renderAt("/admin/health", {
      "GET /api/admin/health": () => Response.json(health()),
      "GET /api/admin/qlever": () => Response.json(qleverAdmin()),
      "POST /api/admin/qlever/rollback": () => Response.json({ ...ACTIVE, generation: 4 }),
    });
    const rollback = await screen.findByRole("button", { name: "Roll back to the previous index" });
    await userEvent.click(rollback);
    expect(await screen.findByText("Rolled back: generation 4 is active.")).toBeTruthy();
    expect(requests.some((r) => r.url.endsWith("/api/admin/qlever/rollback"))).toBe(true);
    cleanup();

    renderAt("/admin/health", {
      "GET /api/admin/health": () => Response.json(health()),
      "GET /api/admin/qlever": () =>
        Response.json(
          qleverAdmin({
            current: {
              id: "0193a0b0-0000-7000-8000-000000000002",
              phase: "replaying",
              trigger: "manual",
              requested_by: null,
              reason: null,
              from_generation: 3,
              name: "lae-r20261205T100000000000Z",
              port: 7011,
              dir: null,
              export: null,
              replayed_through: 130,
              blocked_at: null,
              blocked_since: null,
              error: null,
              requested_at: "2026-12-05T10:00:00Z",
              started_at: "2026-12-05T10:00:01Z",
              updated_at: "2026-12-05T10:05:00Z",
              finished_at: null,
            },
          }),
        ),
    });
    expect(await screen.findByText(/Rebuild replaying \(manual\)/)).toBeTruthy();
    expect(screen.getByText(/Replayed through event 130/)).toBeTruthy();
    for (const name of ["Rebuild now", "Roll back to the previous index"]) {
      expect((screen.getByRole("button", { name }) as HTMLButtonElement).disabled).toBe(true);
    }
  });
});

describe("SettingsPage", () => {
  it("lists every setting with its version", async () => {
    renderAt("/admin/settings", { "GET /api/admin/settings": () => Response.json(SETTINGS) });
    expect(await screen.findByRole("heading", { level: 1, name: "System settings" })).toBeTruthy();
    const ttl = await screen.findByTestId("setting-draft_ttl_days");
    expect(within(ttl).getByLabelText("Draft lifetime (days)")).toHaveProperty("value", "30");
    expect(within(ttl).getByText("Default value (never changed).")).toBeTruthy();
    const deny = screen.getByTestId("setting-egress_deny");
    expect(within(deny).getByLabelText("Blocked hosts for fetched URLs")).toHaveProperty(
      "value",
      "internal.example",
    );
    expect(within(deny).getByText(/Version 2, changed/)).toBeTruthy();
  });

  it("saves a value with the version it showed", async () => {
    let body: unknown = null;
    renderAt("/admin/settings", {
      "GET /api/admin/settings": () => Response.json(SETTINGS),
      "PUT /api/admin/settings/egress_deny": async (request) => {
        body = await request.json();
        return Response.json({
          ...setting("egress_deny", ["a.example", "b.example"], 3),
          broadcast: "not_needed",
          publishes_in_flight: 0,
        });
      },
    });
    const deny = await screen.findByTestId("setting-egress_deny");
    const field = within(deny).getByLabelText("Blocked hosts for fetched URLs");
    await userEvent.clear(field);
    await userEvent.type(field, "a.example{Enter} b.example {Enter}{Enter}");
    await userEvent.click(within(deny).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(body).toEqual({ value: ["a.example", "b.example"], version: 2 }));
    expect(await screen.findByText(/Saved \(version 3\)/)).toBeTruthy();
  });

  it("turns maintenance mode on and reports a conflict", async () => {
    let calls = 0;
    renderAt("/admin/settings", {
      "GET /api/admin/settings": () => Response.json(SETTINGS),
      "PUT /api/admin/settings/maintenance_mode": () => {
        calls += 1;
        return calls === 1
          ? Response.json({
              ...setting("maintenance_mode", true, 1),
              broadcast: "sent",
              publishes_in_flight: 1,
            })
          : errorResponse(409, "LAE-OPS-004", "/api/admin/settings/maintenance_mode", {
              key: "maintenance_mode",
              version: 2,
            });
      },
    });
    const mode = await screen.findByTestId("setting-maintenance_mode");
    await userEvent.click(within(mode).getByRole("checkbox", { name: "Maintenance mode" }));
    await userEvent.click(within(mode).getByRole("button", { name: "Save" }));
    expect(
      await screen.findByText(
        /Saved \(version 1\).*1 write \(publish, batch, merge or delete\) that started before is still running/,
      ),
    ).toBeTruthy();
    await userEvent.click(
      within(screen.getByTestId("setting-maintenance_mode")).getByRole("button", { name: "Save" }),
    );
    expect(
      await screen.findByText(
        "Someone else changed maintenance_mode in the meantime. Reload the settings and try again.",
      ),
    ).toBeTruthy();
  });

  it("refuses a number that is not one before sending", async () => {
    const requests = renderAt("/admin/settings", {
      "GET /api/admin/settings": () => Response.json(SETTINGS),
    });
    const ttl = await screen.findByTestId("setting-draft_ttl_days");
    const field = within(ttl).getByLabelText("Draft lifetime (days)");
    await userEvent.clear(field);
    await userEvent.type(field, "ten");
    await userEvent.click(within(ttl).getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Enter a whole number.")).toBeTruthy();
    expect(requests.some((r) => r.method === "PUT")).toBe(false);
  });
});
