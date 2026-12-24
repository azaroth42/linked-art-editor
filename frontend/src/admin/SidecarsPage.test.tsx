import { QueryClient } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Suspense } from "react";
import { I18nextProvider } from "react-i18next";
import { createMemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { EDITOR, errorResponse, type Routes, stubFetch } from "../api/testing.ts";
import { App } from "../app/App.tsx";
import { routes } from "../app/routes.tsx";
import { createI18n, DEFAULT_LANGUAGE } from "../i18n/index.ts";
import type { SidecarDataset } from "./useSidecars.ts";

const ADMIN = { ...EDITOR, roles: ["System Admin"], permissions: ["manage_system"] };

function dataset(id: string, extra: Partial<SidecarDataset> = {}): SidecarDataset {
  return {
    id,
    version: null,
    graph_iri: null,
    entity_count: 0,
    loaded_at: null,
    status: "unloaded",
    manifest: {},
    in_index: null,
    ...extra,
  };
}

const DATASETS = [
  dataset("aat", {
    version: "2026-12",
    graph_iri: "urn:graph:sidecar:aat:2026-12",
    entity_count: 52345,
    loaded_at: "2026-12-01T10:00:00Z",
    status: "active",
    in_index: true,
  }),
  dataset("ulan", {
    status: "failed",
    manifest: { last_failure: { version: "2026-11", code: "LAE-SIDECAR-007" } },
  }),
  dataset("tgn"),
  dataset("wikidata"),
  dataset("geonames"),
];

function renderPage(api: Routes, me: Record<string, unknown> = ADMIN) {
  const requests = stubFetch({
    "GET /auth/me": () => Response.json(me),
    "GET /api/notifications": () => Response.json({ items: [], unread: 0 }),
    "GET /api/admin/sidecars": () => Response.json(DATASETS),
    ...api,
  });
  const router = createMemoryRouter(routes, { initialEntries: ["/admin/sidecars"] });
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

describe("SidecarsPage", () => {
  it("lists every dataset with its version, count, status and last failure", async () => {
    renderPage({});
    expect(await screen.findByRole("heading", { level: 1, name: "Sidecar datasets" })).toBeTruthy();
    const table = await screen.findByTestId("sidecar-table");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((row) => within(row).getByRole("rowheader").textContent)).toEqual([
      "Getty AAT",
      "Getty ULAN",
      "Getty TGN",
      "Wikidata subset",
      "GeoNames",
    ]);
    const aat = screen.getByTestId("sidecar-aat");
    expect(aat.textContent).toContain("2026-12");
    expect(aat.textContent).toContain("52,345");
    expect(screen.getByTestId("sidecar-status-aat").textContent).toBe("Active");
    expect(screen.getByTestId("sidecar-status-ulan").textContent).toBe("Failed");
    expect(screen.getByTestId("sidecar-ulan").textContent).toContain(
      "Loading version 2026-11 failed (LAE-SIDECAR-007).",
    );
  });

  it("says when a live version waits for the next index rebuild", async () => {
    renderPage({
      "GET /api/admin/sidecars": () =>
        Response.json([
          dataset("aat", { version: "1", status: "active", in_index: true }),
          dataset("tgn", { version: "2", status: "active", in_index: false }),
          dataset("ulan"),
        ]),
    });
    const note = await screen.findByTestId("sidecar-not-in-index-tgn");
    expect(note.textContent).toBe("Not in the search index yet. The next index rebuild adds it.");
    expect(screen.getByTestId("sidecar-status-tgn").textContent).toBe("Active");
    expect(screen.queryByTestId("sidecar-not-in-index-aat")).toBeNull();
    expect(screen.queryByTestId("sidecar-not-in-index-ulan")).toBeNull();
  });

  // jsdom's File cannot go into Node's FormData, so the upload itself is left to the e2e test
  // (e2e/sidecars.spec.ts); here a file only disables the server path.
  it("sends the version, server path and prune flag as multipart form data", async () => {
    const user = userEvent.setup();
    const requests = renderPage({
      "POST /api/admin/sidecars/tgn/load": () =>
        Response.json(dataset("tgn", { status: "loading" }), { status: 202 }),
    });
    const row = await screen.findByTestId("sidecar-tgn");
    const open = within(row).getByRole("button", { name: "Load a version" });
    expect(open.getAttribute("aria-expanded")).toBe("false");
    await user.click(open);
    expect(open.getAttribute("aria-expanded")).toBe("true");
    const form = within(row).getByRole("form", { name: "Load a version of Getty TGN" });
    const start = within(form).getByRole("button", { name: "Start loading" });
    expect((start as HTMLButtonElement).disabled).toBe(true);
    await user.type(within(form).getByLabelText("Version"), "2026-12");
    const path = within(form).getByLabelText("Or a file on the server") as HTMLInputElement;
    const file = within(form).getByLabelText("JSONL file to upload");
    await user.upload(file, new File(["{}\n"], "tgn.jsonl", { type: "application/x-ndjson" }));
    expect(path.disabled).toBe(true);
    await user.upload(file, []);
    expect(path.disabled).toBe(false);
    await user.type(path, "tgn/raw/tgn.jsonl.gz");
    await user.click(within(form).getByLabelText("Delete entities the new version lacks"));
    await user.click(start);
    await waitFor(() => {
      expect(within(row).queryByRole("form")).toBeNull();
    });
    const load = requests.find((request) => request.method === "POST");
    if (load === undefined) {
      throw new Error("no load request");
    }
    expect(load.url).toMatch(/\/api\/admin\/sidecars\/tgn\/load$/);
    const body = await load.formData();
    expect(body.get("version")).toBe("2026-12");
    expect(body.get("path")).toBe("tgn/raw/tgn.jsonl.gz");
    expect(body.get("prune")).toBe("true");
    expect(body.get("file")).toBeNull();
  });

  it("shows the error code's message when a server path is refused", async () => {
    const user = userEvent.setup();
    renderPage({
      "POST /api/admin/sidecars/wikidata/load": () =>
        errorResponse(422, "LAE-SIDECAR-003", "/api/admin/sidecars/wikidata/load", {
          path: "/etc/passwd",
        }),
    });
    const row = await screen.findByTestId("sidecar-wikidata");
    await user.click(within(row).getByRole("button", { name: "Load a version" }));
    const form = within(row).getByRole("form", { name: "Load a version of Wikidata subset" });
    await user.type(within(form).getByLabelText("Version"), "v1");
    await user.type(within(form).getByLabelText("Or a file on the server"), "/etc/passwd");
    await user.click(within(form).getByRole("button", { name: "Start loading" }));
    expect(
      await within(form).findByText(
        "The file /etc/passwd cannot be read, or is outside the sidecar directory.",
      ),
    ).toBeTruthy();
  });

  it("unloads a dataset only after the confirmation", async () => {
    const user = userEvent.setup();
    const requests = renderPage({
      "POST /api/admin/sidecars/aat/unload": () => Response.json(dataset("aat")),
    });
    const row = await screen.findByTestId("sidecar-aat");
    await user.click(within(row).getByRole("button", { name: "Unload" }));
    expect(row.textContent).toContain("Unload Getty AAT?");
    await user.click(within(row).getByRole("button", { name: "Cancel" }));
    expect(requests.some((request) => request.method === "POST")).toBe(false);
    await user.click(within(row).getByRole("button", { name: "Unload" }));
    await user.click(within(row).getByRole("button", { name: "Unload now" }));
    await waitFor(() => {
      expect(requests.some((request) => request.url.endsWith("/aat/unload"))).toBe(true);
    });
  });

  it("is forbidden without manage_system", async () => {
    const requests = renderPage({}, EDITOR);
    expect(await screen.findByRole("heading", { level: 1 })).toBeTruthy();
    expect(screen.queryByTestId("sidecar-table")).toBeNull();
    expect(requests.some((request) => request.url.includes("/api/admin/sidecars"))).toBe(false);
  });
});
