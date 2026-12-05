/**
 * The Grid view (Step 2.8) against stubbed API answers: rows and columns, fill-down staged and
 * committed through the review dialog, batch publish per row (validate, then publish with the
 * check's `draft_states`), and an opened row drawing slot widgets on its draft. The live draft
 * (`useRecordDoc`) is a local document: no WebSocket.
 */
import { QueryClient } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Suspense } from "react";
import { I18nextProvider } from "react-i18next";
import { createMemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import type * as Y from "yjs";

import { EDITOR, type Routes, stubFetch } from "../api/testing.ts";
import { App } from "../app/App.tsx";
import { routes } from "../app/routes.tsx";
import { hydrate } from "../crdt/hydrate.ts";
import type { RecordDoc } from "../crdt/useRecordDoc.ts";
import { PROFILE } from "../editor/validation/testing.ts";
import { createI18n, DEFAULT_LANGUAGE } from "../i18n/index.ts";
import { AAT } from "../widgets/testing.tsx";

const mocked = vi.hoisted(() => ({ live: null as RecordDoc | null }));

vi.mock("../crdt/useRecordDoc.ts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../crdt/useRecordDoc.ts")>()),
  useRecordDoc: () => mocked.live,
}));

const CONTEXT = "https://linked.art/ns/v1/linked-art.json";
const PAINTING = `${AAT}300033618`;
const PRINT = `${AAT}300041273`;
const IDS = [
  "0192f0c1-7b1e-7c3a-9d2e-000000000001",
  "0192f0c1-7b1e-7c3a-9d2e-000000000002",
  "0192f0c1-7b1e-7c3a-9d2e-000000000003",
];
const BATCH = "0192f0c1-7b1e-7c3a-9d2e-0000000000b1";

function record(n: number, types: { id: string; label: string }[]) {
  return {
    "@context": CONTEXT,
    id: `https://data.test/id/${IDS[n - 1] ?? ""}`,
    type: "HumanMadeObject",
    _label: `Object ${String(n)}`,
    identified_by: [{ type: "Name", content: `Object ${String(n)}` }],
    classified_as: types.map(({ id, label }) => ({ id, type: "Type", _label: label })),
  };
}

const RECORDS = [
  record(1, [{ id: PAINTING, label: "paintings" }]),
  record(2, [{ id: PRINT, label: "prints" }]),
  record(3, []),
];

function liveDraft(doc: Y.Doc): RecordDoc {
  return {
    doc,
    provider: null,
    session: { doc, localOrigin: {} } as unknown as RecordDoc["session"],
    undo: () => undefined,
    redo: () => undefined,
    connected: true,
    synced: true,
    closeCode: null,
    peers: [],
    readOnly: false,
    editsPaused: false,
    canUndo: false,
    canRedo: false,
  };
}

function renderGrid(api: Routes = {}, path = `/grid?ids=${IDS.join(",")}`, user = EDITOR) {
  const recordRoutes: Routes = {};
  IDS.forEach((id, index) => {
    recordRoutes[`GET /api/records/${id}`] = () =>
      Response.json(RECORDS[index], {
        headers: { "X-Draft-Epoch": "1", "X-Label-Language": "en" },
      });
  });
  const requests = stubFetch({
    "GET /auth/me": () => Response.json(user),
    "POST /api/batches/selection": () => Response.json({ record_ids: IDS }),
    "GET /api/profiles/HumanMadeObject": () => Response.json(PROFILE),
    "GET /api/profiles": () => Response.json({ classes: ["HumanMadeObject"] }),
    "GET /api/vocab/bundle": () => Response.json({ version: "v1", vocabularies: [], bindings: [] }),
    ...recordRoutes,
    ...api,
  });
  const router = createMemoryRouter(routes, { initialEntries: [path] });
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

function rowOf(n: number): HTMLElement {
  const row = document.querySelector<HTMLElement>(`tr[data-record="${IDS[n - 1] ?? ""}"]`);
  if (row === null) {
    throw new Error(`no row ${String(n)}`);
  }
  return row;
}

/** Every row loaded and the profile's columns shown. */
async function loaded(): Promise<void> {
  await waitFor(() => expect(within(rowOf(3)).getByText("Object 3")).toBeDefined());
  await screen.findByRole("columnheader", { name: "Type_of_work" });
}

async function bodies(requests: Request[], suffix: string): Promise<unknown[]> {
  return Promise.all(
    requests
      .filter((request) => request.method === "POST" && request.url.endsWith(suffix))
      .map((request) => request.clone().json() as Promise<unknown>),
  );
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  mocked.live = null;
});

describe("GridView", () => {
  it("shows the selector's records with the profile's columns, read-only", async () => {
    const { requests } = renderGrid();
    await screen.findByRole("heading", { level: 1, name: "Grid" });
    expect(await screen.findByText("3 records, none selected")).toBeDefined();
    await loaded();
    const headers = screen.getAllByRole("columnheader").map((cell) => cell.textContent);
    expect(headers.slice(1)).toEqual([
      "Record",
      "Title",
      "Identifiers",
      "Type_of_work",
      "Creator",
      "Production_date",
      "Production_place",
    ]);
    expect(within(rowOf(1)).getByText("paintings")).toBeDefined();
    expect(within(rowOf(2)).getByText("prints")).toBeDefined();
    expect(within(rowOf(1)).queryByRole("textbox")).toBeNull();
    expect(await bodies(requests, "/api/batches/selection")).toEqual([
      { selector: { ids: IDS, uses: false }, old_uris: [] },
    ]);
  });

  it("asks for records when the URL names none", async () => {
    renderGrid({}, "/grid");
    expect(await screen.findByText(/Open it from the search workbench/)).toBeDefined();
  });

  it("fills a classification down to the selected rows through a reviewed batch", async () => {
    const user = userEvent.setup();
    const view = {
      id: BATCH,
      kind: "find_replace",
      status: "staged",
      created_by: EDITOR.id,
      created_at: "2026-12-03T10:00:00Z",
      committed_at: null,
      reverted_at: null,
      operation: {
        path: "classified_as",
        old_uris: [PRINT],
        new: { id: PAINTING, type: "Type", label: "paintings" },
        add_missing: true,
      },
      records: [
        { record_id: IDS[1], version_before: 1, paths: ["/classified_as/0"] },
        { record_id: IDS[2], version_before: 1, paths: ["/classified_as/-"] },
      ],
      selected: 2,
      active_drafts: [],
      committed: [],
      reverted: [],
    };
    const { requests } = renderGrid({
      "POST /api/batches/fill-down": () => Response.json(view, { status: 201 }),
      [`POST /api/batches/${BATCH}/commit`]: () =>
        Response.json({
          batch_id: BATCH,
          status: "committed",
          committed_at: "2026-12-03T10:01:00Z",
          written: [IDS[1], IDS[2]],
          refused: [],
          chunks: 1,
        }),
    });
    await loaded();
    const fill = within(rowOf(1)).getByRole("button", {
      name: "Fill down Type_of_work from Object 1",
    });
    expect((fill as HTMLButtonElement).disabled).toBe(true);
    await user.click(screen.getByRole("checkbox", { name: "Select Object 2" }));
    await user.click(screen.getByRole("checkbox", { name: "Select Object 3" }));
    expect(screen.getByText("3 records, 2 selected")).toBeDefined();
    await user.click(fill);
    const dialog = await screen.findByRole("dialog", { name: "Fill down: Type_of_work" });
    expect(within(dialog).getByTestId("fill-value").textContent).toBe("Value to copy: paintings");
    await user.click(
      within(dialog).getByRole("checkbox", {
        name: "Replace the values the rows have in this column",
      }),
    );
    await user.click(within(dialog).getByRole("button", { name: "Review" }));
    const review = await screen.findByRole("dialog", { name: "Review the batch edit" });
    expect(await bodies(requests, "/api/batches/fill-down")).toEqual([
      {
        record_ids: [IDS[1], IDS[2]],
        path: "classified_as",
        value: { id: PAINTING, type: "Type", label: "paintings" },
        replace: [PRINT],
      },
    ]);
    expect(within(review).getByTestId("batch-operation").textContent).toBe(
      "Set paintings at classified_as in 2 records.",
    );
    await user.click(within(review).getByRole("button", { name: "Commit" }));
    expect((await within(review).findByTestId("batch-written")).textContent).toBe(
      "2 records were written (1 transaction).",
    );
    expect(within(review).getByRole("button", { name: "Revert this batch" })).toBeDefined();
  });

  it("publishes the selected rows one by one and reports each", async () => {
    const user = userEvent.setup();
    const state = (n: number) => ({ record_id: IDS[n - 1], draft_epoch: 1, last_update_id: n });
    const { requests } = renderGrid({
      [`POST /api/records/${IDS[0]}/draft/validate`]: () =>
        Response.json({ items: [], stubs: {}, draft_states: [state(1)], ok: true }),
      [`POST /api/records/${IDS[0]}/draft/diff`]: () =>
        Response.json({
          record_id: IDS[0],
          from_version: 1,
          to_version: null,
          draft_epoch: 1,
          changes: [{ kind: "set_value", path: "/x" }],
        }),
      [`POST /api/records/${IDS[0]}/publish`]: () =>
        Response.json({ version: 2, published: [IDS[0]], draft_epoch: 2 }),
      [`POST /api/records/${IDS[1]}/draft/validate`]: () =>
        Response.json({
          items: [
            {
              code: "LAE-SHACL-001",
              path: "/classified_as",
              severity: "violation",
              params: {},
              message_en: "x",
            },
          ],
          stubs: {},
          draft_states: [state(2)],
          ok: false,
        }),
      [`POST /api/records/${IDS[1]}/draft/diff`]: () =>
        Response.json({
          record_id: IDS[1],
          from_version: 1,
          to_version: null,
          draft_epoch: 1,
          changes: [{ kind: "set_value", path: "/x" }],
        }),
    });
    await loaded();
    await user.click(screen.getByRole("checkbox", { name: "Select Object 1" }));
    await user.click(screen.getByRole("checkbox", { name: "Select Object 2" }));
    await user.click(screen.getByRole("button", { name: "Batch publish (2)" }));
    const dialog = await screen.findByRole("dialog", { name: "Publish 2 records" });
    await user.type(within(dialog).getByLabelText("Edit summary (optional)"), "Grid fixes");
    await user.click(within(dialog).getByRole("button", { name: "Publish" }));
    await waitFor(() =>
      expect(
        within(dialog)
          .getAllByTestId("publish-outcome")
          .map((item) => item.getAttribute("data-kind")),
      ).toEqual(["published", "violations"]),
    );
    const outcomes = within(dialog).getAllByTestId("publish-outcome");
    expect(outcomes[0]?.textContent).toBe("Object 1: published as version 2");
    expect(outcomes[1]?.textContent).toBe(
      "Object 2: not published: the check found errors (LAE-SHACL-001)",
    );
    expect(await bodies(requests, `/api/records/${IDS[0]}/publish`)).toEqual([
      { summary: "Grid fixes", accepted_warnings: [], draft_states: [state(1)] },
    ]);
    expect(await bodies(requests, `/api/records/${IDS[1]}/publish`)).toEqual([]);
  });

  it("opens a row on its draft and draws the slot widgets in the cells", async () => {
    const user = userEvent.setup();
    mocked.live = liveDraft(hydrate(RECORDS[0] as Record<string, unknown>));
    renderGrid();
    await loaded();
    await user.click(screen.getByRole("button", { name: "Open Object 1 for editing" }));
    await waitFor(() => expect(rowOf(1).getAttribute("data-open")).toBe("true"));
    expect(within(rowOf(1)).getByText("Editing the draft")).toBeDefined();
    expect(rowOf(1).querySelector('[data-slot="title"]')).not.toBeNull();
    expect(within(rowOf(1)).getAllByRole("textbox").length).toBeGreaterThan(0);
    await user.click(screen.getByRole("button", { name: "Close Object 1" }));
    expect(rowOf(1).getAttribute("data-open")).toBeNull();
  });
});
