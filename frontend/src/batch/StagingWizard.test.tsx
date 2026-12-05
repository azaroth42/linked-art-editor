import { File as NodeFile } from "node:buffer";

import { QueryClient } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Suspense } from "react";
import { I18nextProvider } from "react-i18next";
import { createMemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { BatchView, ImportItem } from "../api/hooks/batches.ts";
import { EDITOR, errorResponse, type Routes, stubFetch } from "../api/testing.ts";
import { App } from "../app/App.tsx";
import { routes } from "../app/routes.tsx";
import { createI18n, DEFAULT_LANGUAGE } from "../i18n/index.ts";

const BATCH = "0192f0c1-7b1e-7c3a-9d2e-0000000000b1";
const CREATED = "0192f0c1-7b1e-7c3a-9d2e-0000000000c1";
const EXISTING = "https://data.test/id/0192f0c1-7b1e-7c3a-9d2e-0000000000e1";
const SERVER_PROSE = "Server prose that the wizard must never show";

function slot(id: string, label: string, widget: string, path = id) {
  return {
    id,
    label: { en: label },
    help_text: null,
    path,
    widget,
    value_set: null,
    allowed_classes: null,
    multiple: false,
    required: false,
    advanced: false,
  };
}

const PROFILE = {
  class: "HumanMadeObject",
  version: 1,
  sections: [
    {
      id: "main",
      label: { en: "Main" },
      advanced: false,
      slots: [
        slot("title", "Title", "text", "identified_by[Name]"),
        slot("production", "Production", "production", "produced_by.part"),
        slot("acquisition", "Acquisition", "event", "acquired_by"),
        slot("destruction", "Destruction", "event", "destroyed_by"),
      ],
    },
  ],
  grid_columns: null,
};

function view(digest: string, overrides: Partial<BatchView> = {}): BatchView {
  return {
    id: BATCH,
    kind: "import",
    status: "staged",
    created_by: EDITOR.id,
    created_at: "2026-12-04T10:00:00Z",
    committed_at: null,
    reverted_at: null,
    operation: null,
    records: [],
    selected: 3,
    active_drafts: [],
    committed: [],
    reverted: [],
    import_summary: {
      format: "csv",
      source_name: "items.csv",
      source_sha256: "0".repeat(64),
      source_bytes: 42,
      mapping: null,
      items: 3,
      by_kind: { create: 2, invalid: 1 },
      by_decision: { create: 1, skip: 1 },
      by_severity: { violation: 1, warning: 1, none: 1 },
      by_code: { "LAE-IMPORT-012": 1, "LAE-SHACL-002": 1 },
      duplicates: 1,
      unmapped_headers: [],
    },
    review_digest: digest,
    ...overrides,
  };
}

function item(seq: number, overrides: Partial<ImportItem> = {}): ImportItem {
  return {
    seq,
    source: `row ${String(seq + 1)}`,
    kind: "create",
    record_id: CREATED,
    version_before: 0,
    source_uri: null,
    record: null,
    diagnostics: [],
    candidates: [],
    duplicate_of: null,
    decision: "create",
    unit: seq,
    commit_outcome: null,
    revert_outcome: null,
    ...overrides,
  };
}

const ITEMS: ImportItem[] = [
  item(0, {
    diagnostics: [
      {
        code: "LAE-SHACL-002",
        path: "/identified_by",
        severity: "warning",
        params: {},
        message_en: SERVER_PROSE,
      },
    ],
  }),
  item(1, {
    candidates: [
      {
        uri: EXISTING,
        type: "HumanMadeObject",
        label: "The Engine",
        source: "local",
        reason: "label",
      },
    ],
    duplicate_of: EXISTING,
    decision: "skip",
  }),
  item(2, {
    kind: "invalid",
    record_id: null,
    decision: null,
    diagnostics: [
      {
        code: "LAE-IMPORT-012",
        path: "",
        severity: "violation",
        params: { id: "https://data.test/id/x", reason: "not_found" },
        message_en: SERVER_PROSE,
      },
    ],
  }),
];

const COMMITTED = {
  batch_id: BATCH,
  status: "committed",
  committed_at: "2026-12-04T10:05:00Z",
  written: [CREATED],
  refused: [
    {
      record_id: null,
      version_before: null,
      version_after: null,
      code: "LAE-IMPORT-023",
      params: { seq: 2 },
    },
  ],
  chunks: 1,
};

function renderWizard(extra: Routes, path = "/import") {
  const requests = stubFetch({
    "GET /auth/me": () => Response.json(EDITOR),
    "GET /api/profiles": () => Response.json({ classes: ["Person", "HumanMadeObject"] }),
    "GET /api/profiles/HumanMadeObject": () => Response.json(PROFILE),
    [`GET /api/batches/${BATCH}/items`]: (request) => {
      const query = new URL(request.url).searchParams;
      let found = query.get("outcome") === null ? ITEMS : [];
      if (query.get("duplicates") === "true") {
        found = found.filter((entry) => entry.candidates.length > 0);
      }
      return Response.json({ total: found.length, items: found });
    },
    ...extra,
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

function sent(requests: Request[], method: string, suffix: string): Request[] {
  return requests.filter(
    (request) => request.method === method && new URL(request.url).pathname.endsWith(suffix),
  );
}

/** Node's (undici's) `FormData` class, which jsdom's global hides. */
async function nodeFormData(): Promise<typeof FormData> {
  const body = new URLSearchParams("a=1");
  const parsed = await new Request("http://localhost/", { method: "POST", body }).formData();
  return parsed.constructor as typeof FormData;
}

/**
 * The parts of a multipart body by name (a file part as `file:<filename>`). Parsed by hand:
 * undici's own parser builds jsdom's `File` under jsdom and refuses it.
 */
function multipart(body: string): Record<string, string> {
  const boundary = body.slice(0, body.indexOf("\r\n"));
  const parts: Record<string, string> = {};
  for (const part of body.split(boundary).slice(1, -1)) {
    const [head = "", ...rest] = part.split("\r\n\r\n");
    const name = /name="([^"]*)"/.exec(head)?.[1] ?? "";
    const file = /filename="([^"]*)"/.exec(head)?.[1];
    parts[file === undefined ? name : `${name}:${file}`] = rest.join("\r\n\r\n").slice(0, -2);
  }
  return parts;
}

async function json(request: Request | undefined): Promise<unknown> {
  return request === undefined ? undefined : await request.clone().json();
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("StagingWizard", () => {
  it("walks upload, mapping, summary, duplicates and commit", async () => {
    const user = userEvent.setup();
    let current = view("digest-1");
    const { requests } = renderWizard({
      "POST /api/batches/import/inspect": () =>
        Response.json({
          headers: ["id", "Title", "Acquired"],
          rows: [["", "The Engine", "1900"]],
        }),
      "POST /api/batches/import": () => Response.json(current, { status: 201 }),
      [`GET /api/batches/${BATCH}`]: () => Response.json(current),
      [`PUT /api/batches/${BATCH}/decisions`]: () => {
        current = view("digest-2");
        return Response.json(current);
      },
      [`POST /api/batches/${BATCH}/commit`]: () => Response.json(COMMITTED),
    });

    expect(await screen.findByRole("heading", { level: 1, name: "Import records" })).toBeTruthy();
    // Node's FormData and File: the request is Node's (undici), which refuses jsdom's.
    vi.stubGlobal("FormData", await nodeFormData());
    const file = new NodeFile(["id,Title,Acquired\n,The Engine,1900\n"], "items.csv", {
      type: "text/csv",
    });
    await user.upload(screen.getByLabelText(/^File/), file as unknown as File);
    expect(screen.getByRole("radio", { name: "CSV" })).toHaveProperty("checked", true);
    await user.click(screen.getByRole("button", { name: "Read the columns" }));
    await user.selectOptions(await screen.findByLabelText("Record class"), "HumanMadeObject");

    // The dropdowns list the class's profile slots; a widget the import cannot fill is disabled.
    // A single event is one widget, but its date and place can be filled (issues #199, #200).
    const title = await screen.findByRole("combobox", { name: "Column Title" });
    const options = within(title).getAllByRole("option");
    expect(options.map((option) => option.textContent)).toEqual([
      "Not imported",
      "Title",
      "Production",
      "Acquisition (cannot be imported)",
      "Destruction (cannot be imported)",
      "Destruction: date",
      "Destruction: place",
    ]);
    expect(options.map((option) => (option as HTMLOptionElement).disabled)).toEqual([
      false,
      false,
      false,
      true,
      true,
      false,
      false,
    ]);
    expect(options.map((option) => (option as HTMLOptionElement).value).slice(-2)).toEqual([
      "destruction_date",
      "destruction_place",
    ]);
    expect(screen.getByTestId("import-id-column").textContent).toContain("updates");
    expect(screen.queryByRole("combobox", { name: "Column id" })).toBeNull();
    await user.selectOptions(title, "title");
    await user.click(screen.getByRole("button", { name: "Stage the import" }));

    const staged = sent(requests, "POST", "/api/batches/import")[0];
    const form = multipart((await staged?.clone().text()) ?? "");
    expect(form.format).toBe("csv");
    expect(JSON.parse(form.mapping ?? "")).toEqual({
      class: "HumanMadeObject",
      columns: { Title: "title" },
    });
    expect(Object.keys(form)).toEqual(["file:items.csv", "format", "mapping"]);

    // The summary: counts by severity and by code, from import_summary.
    const summary = await screen.findByTestId("import-summary");
    const bySeverity = within(summary).getByRole("list", {
      name: "Items by their most severe finding",
    });
    expect(
      within(bySeverity)
        .getAllByRole("listitem")
        .map((li) => li.textContent),
    ).toEqual(["Errors: 1", "Warnings: 1", "No findings: 1"]);
    const byCode = within(summary).getByRole("list", { name: "Items by finding" });
    expect(
      within(byCode)
        .getAllByRole("listitem")
        .map((li) => li.textContent),
    ).toEqual(["LAE-IMPORT-012: 1", "LAE-SHACL-002: 1"]);
    expect(summary.textContent).toContain("1 item has a probable duplicate.");
    expect(screen.getByTestId("import-batch-id").textContent).toContain(BATCH);

    // The duplicate: "Create anyway" is a PUT of the decision.
    await user.selectOptions(
      await screen.findByRole("combobox", { name: "Decision for item 2" }),
      "create",
    );
    await waitFor(() => {
      expect(sent(requests, "PUT", "/decisions")).toHaveLength(1);
    });
    expect(await json(sent(requests, "PUT", "/decisions")[0])).toEqual({
      decisions: [{ seq: 1, decision: "create", duplicate_of: null }],
    });
    // … or one decision for every probable duplicate at once.
    await user.selectOptions(
      screen.getByRole("combobox", { name: "Decision for every probable duplicate" }),
      "link",
    );
    await user.click(screen.getByRole("button", { name: "Apply to all" }));
    await waitFor(() => {
      expect(sent(requests, "PUT", "/decisions")).toHaveLength(2);
    });
    expect(await json(sent(requests, "PUT", "/decisions")[1])).toEqual({
      decisions: [{ seq: 1, decision: "link", duplicate_of: EXISTING }],
    });

    await user.click(screen.getByRole("button", { name: "Commit" }));
    expect(await screen.findByTestId("import-written")).toHaveProperty(
      "textContent",
      "1 record was written.",
    );
    expect(await json(sent(requests, "POST", "/commit")[0])).toEqual({
      review_digest: "digest-2",
      accept_warnings: false,
    });
    expect(screen.getByTestId("import-not-written").textContent).toBe("1 item was not written.");
  });

  it("commits with the digest it shows and asks again when it changed", async () => {
    const user = userEvent.setup();
    let current = view("digest-1");
    let commits = 0;
    const { requests } = renderWizard(
      {
        [`GET /api/batches/${BATCH}`]: () => Response.json(current),
        [`PUT /api/batches/${BATCH}/decisions`]: () => {
          current = view("digest-2");
          return Response.json(current);
        },
        [`POST /api/batches/${BATCH}/commit`]: () => {
          commits += 1;
          if (commits === 1) {
            current = view("digest-3"); // somebody changed the import meanwhile
            return errorResponse(409, "LAE-IMPORT-005", `/api/batches/${BATCH}/commit`, {
              review_digest: "digest-3",
            });
          }
          return Response.json(COMMITTED);
        },
      },
      `/import?batch=${BATCH}`,
    );
    const accept = await screen.findByRole("checkbox", {
      name: "Publish records that have warnings",
    });

    // A decision change fetches a new view and clears the tick.
    await user.click(accept);
    expect(accept).toHaveProperty("checked", true);
    await user.selectOptions(
      await screen.findByRole("combobox", { name: "Decision for item 2" }),
      "create",
    );
    await waitFor(() => {
      expect(accept).toHaveProperty("checked", false);
    });

    // The commit carries the digest of the view on screen, and the tick only when ticked.
    await user.click(accept);
    await user.click(screen.getByRole("button", { name: "Commit" }));
    expect((await screen.findByRole("alert")).textContent).toBe(
      "The import changed since you reviewed it. Review it again, then commit.",
    );
    expect(await json(sent(requests, "POST", "/commit")[0])).toEqual({
      review_digest: "digest-2",
      accept_warnings: true,
    });
    // The view is reloaded and the tick cleared; nothing is sent again without a click.
    await waitFor(() => {
      expect(accept).toHaveProperty("checked", false);
    });
    await waitFor(() => {
      expect(sent(requests, "GET", `/api/batches/${BATCH}`).length).toBeGreaterThanOrEqual(2);
    });
    expect(sent(requests, "POST", "/commit")).toHaveLength(1);

    await user.click(screen.getByRole("button", { name: "Commit" }));
    expect(await screen.findByTestId("import-written")).toBeTruthy();
    expect(await json(sent(requests, "POST", "/commit")[1])).toEqual({
      review_digest: "digest-3",
      accept_warnings: false,
    });
  });

  it("shows codes, not server text, and offers Revert after the commit", async () => {
    const user = userEvent.setup();
    let current = view("digest-1");
    const { requests } = renderWizard(
      {
        [`GET /api/batches/${BATCH}`]: () => Response.json(current),
        [`POST /api/batches/${BATCH}/commit`]: () => {
          current = view("digest-1", { status: "committed" });
          return Response.json(COMMITTED);
        },
        [`POST /api/batches/${BATCH}/revert`]: () =>
          Response.json({
            batch_id: BATCH,
            status: "reverted",
            reverted_at: "2026-12-04T10:10:00Z",
            restored: [],
            left: [
              {
                record_id: CREATED,
                version_before: 2,
                version_after: null,
                code: "LAE-REC-007",
                params: { seq: 0, total: 1, records: ["https://x"], vocabularies: [] },
              },
            ],
            chunks: 1,
          }),
      },
      `/import?batch=${BATCH}`,
    );

    const findings = await screen.findAllByTestId("import-finding");
    expect(findings.map((finding) => finding.dataset.code)).toEqual([
      "LAE-SHACL-002",
      "LAE-IMPORT-012",
    ]);
    expect(findings[1]?.textContent).toContain(
      "The id of this item names no record it may create or update (not_found).",
    );
    expect(document.body.textContent).not.toContain(SERVER_PROSE);
    expect(screen.queryByRole("button", { name: "Revert" })).toBeNull();

    await user.click(screen.getByRole("button", { name: "Commit" }));
    await user.click(await screen.findByRole("button", { name: "Revert" }));

    expect(await screen.findByTestId("import-restored")).toHaveProperty(
      "textContent",
      "No record was reverted.",
    );
    expect(sent(requests, "POST", "/revert")).toHaveLength(1);
    const left = screen.getAllByTestId("import-finding");
    expect(left.map((finding) => finding.dataset.code)).toEqual(["LAE-REC-007"]);
    expect(document.body.textContent).not.toContain(SERVER_PROSE);
    expect(screen.queryByRole("button", { name: "Revert" })).toBeNull();
  });
});
