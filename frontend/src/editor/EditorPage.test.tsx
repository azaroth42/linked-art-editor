/**
 * The editor page derives the draft's root `_label` with the label language the server sent
 * with the record (`X-Label-Language`, Step 1.19a, contract §5 test 10b; invariant 15). The live
 * draft (`useRecordDoc`) is replaced by a local document: no WebSocket.
 */
import { QueryClient } from "@tanstack/react-query";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Suspense } from "react";
import { I18nextProvider } from "react-i18next";
import { createMemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import type * as Y from "yjs";

import { EDITOR, stubFetch } from "../api/testing.ts";
import { App } from "../app/App.tsx";
import { routes } from "../app/routes.tsx";
import { hydrate } from "../crdt/hydrate.ts";
import { getPath } from "../crdt/paths.ts";
import { project } from "../crdt/project.ts";
import type { JsonObject } from "../crdt/rules.ts";
import type { RecordDoc } from "../crdt/useRecordDoc.ts";
import { createI18n, DEFAULT_LANGUAGE } from "../i18n/index.ts";
import { ENGLISH, FRENCH, PRIMARY_NAME, RECORD_URI } from "../widgets/testing.tsx";
import { PROFILE, servedSchema } from "./validation/testing.ts";

const mocked = vi.hoisted(() => ({
  live: null as RecordDoc | null,
  checked: [] as JsonObject[],
}));

vi.mock("../crdt/useRecordDoc.ts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../crdt/useRecordDoc.ts")>()),
  useRecordDoc: () => mocked.live,
}));

vi.mock("./validation/schemaCheck.ts", async (importOriginal) => {
  const original = await importOriginal<typeof import("./validation/schemaCheck.ts")>();
  return {
    ...original,
    checkSchema: (...args: Parameters<typeof original.checkSchema>) => {
      mocked.checked.push(args[1]);
      return original.checkSchema(...args);
    },
  };
});

const ID = "0192f0c1-7b1e-7c3a-9d2e-5a1b2c3d4e5f";
const CONTEXT = "https://linked.art/ns/v1/linked-art.json";

/** A record with an English and a French primary name, English first. */
const RECORD = {
  "@context": CONTEXT,
  id: RECORD_URI,
  type: "HumanMadeObject",
  _label: "Stored label",
  identified_by: [
    {
      type: "Name",
      content: "The Night Watch",
      classified_as: [{ id: PRIMARY_NAME, type: "Type" }],
      language: [{ id: ENGLISH, type: "Language" }],
    },
    {
      type: "Name",
      content: "La Ronde de nuit",
      classified_as: [{ id: PRIMARY_NAME, type: "Type" }],
      language: [{ id: FRENCH, type: "Language" }],
    },
  ],
};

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

function renderEditor(
  labelLanguage: string,
  document: JsonObject = RECORD,
  live: Partial<RecordDoc> = {},
  recognised: () => Response | Promise<Response> = () => Response.json({ known: {} }),
) {
  const doc = hydrate(document);
  mocked.live = { ...liveDraft(doc), ...live };
  mocked.checked = [];
  stubFetch({
    "GET /auth/me": () => Response.json(EDITOR),
    [`GET /api/records/${ID}`]: () =>
      Response.json(project(doc), {
        headers: { "X-Draft-Epoch": "3", "X-Label-Language": labelLanguage },
      }),
    "GET /api/vocab/recognised-concepts": recognised,
    "GET /api/profiles/HumanMadeObject": () => Response.json(PROFILE),
    "GET /api/profiles/schema/HumanMadeObject": () =>
      Response.json(servedSchema("HumanMadeObject")),
  });
  const router = createMemoryRouter(routes, { initialEntries: [`/edit/${ID}`] });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <I18nextProvider i18n={createI18n(DEFAULT_LANGUAGE)}>
      <Suspense fallback={null}>
        <App router={router} queryClient={queryClient} />
      </Suspense>
    </I18nextProvider>,
  );
  return doc;
}

async function rawLabel(): Promise<unknown> {
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Show JSON-LD" }));
  const raw = await screen.findByTestId("raw-jsonld");
  return (JSON.parse(raw.textContent) as JsonObject)._label;
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  mocked.live = null;
});

describe("EditorPage", () => {
  it.each([
    [4423, true],
    [4404, false],
  ])("after a close with %i, discarding is possible: %s", async (closeCode, possible) => {
    renderEditor("en", RECORD, { connected: false, synced: false, closeCode });
    const discard = await screen.findByRole("button", { name: "Discard draft" });
    expect(discard.hasAttribute("disabled")).toBe(!possible);
    expect(screen.getByRole("button", { name: "Publish…" }).hasAttribute("disabled")).toBe(true);
    if (possible) {
      expect(screen.getByTestId("connection-status").textContent).toContain(
        "This draft is damaged and cannot be opened.",
      );
    }
  });

  it("the editor derives with the label language of the record it loaded", async () => {
    const doc = renderEditor("fr");
    expect(await rawLabel()).toBe("La Ronde de nuit");
    // The drawer's live check got the same derived document.
    // The checks run while their area is closed (issue #392): it is rendered, and hidden.
    expect(screen.queryByRole("complementary", { name: "Checks" })).toBeNull();
    const drawer = await screen.findByRole("complementary", { name: "Checks", hidden: true });
    await within(drawer).findByText("No structural problems. Validate to run every check.");
    await waitFor(() => expect(mocked.checked.length).toBeGreaterThan(0));
    expect(mocked.checked.every((document) => document._label === "La Ronde de nuit")).toBe(true);
    // Nothing was written into the draft for it.
    expect(project(doc)._label).toBe("Stored label");
  });

  it("derives in English when the server says en", async () => {
    renderEditor("en");
    expect(await rawLabel()).toBe("The Night Watch");
    await waitFor(() => expect(mocked.checked.length).toBeGreaterThan(0));
    expect(mocked.checked.every((document) => document._label === "The Night Watch")).toBe(true);
  });
});

describe("EditorPage with concepts that are records here (contract 1.19c)", () => {
  const PREFERRED = "https://data.test/id/preferred-terms";
  const LOCAL = {
    ...RECORD,
    identified_by: [
      { type: "Name", content: "Nachtwacht" },
      {
        type: "Name",
        content: "The Night Watch",
        classified_as: [{ id: PREFERRED, type: "Type" }],
      },
    ],
  };

  it("derives nothing before it knows them, then the label the server gives", async () => {
    let answer: (response: Response) => void = () => undefined;
    const waiting = new Promise<Response>((resolve) => {
      answer = resolve;
    });
    renderEditor("en", LOCAL, {}, () => waiting);
    await screen.findByRole("heading", { level: 1, name: "Edit record" });
    await act(() => new Promise((resolve) => setTimeout(resolve, 50)));
    expect(screen.queryByRole("button", { name: "Show JSON-LD" })).toBeNull();
    expect(mocked.checked).toEqual([]);
    answer(Response.json({ known: { [PREFERRED]: [PRIMARY_NAME] } }));
    await screen.findByRole("heading", { level: 1, name: "The Night Watch, Human-Made Object" });
    expect(await rawLabel()).toBe("The Night Watch");
    await waitFor(() => expect(mocked.checked.length).toBeGreaterThan(0));
    expect(mocked.checked.every((document) => document._label === "The Night Watch")).toBe(true);
  });

  it("opens without them when they cannot be read", async () => {
    renderEditor("en", LOCAL, {}, () => new Response(null, { status: 503 }));
    expect(await rawLabel()).toBe("Nachtwacht");
  });
});

describe("EditorPage heading (#314)", () => {
  afterEach(() => vi.restoreAllMocks());

  it("is the record's label in the reader's language, with the class and the id", async () => {
    vi.spyOn(navigator, "languages", "get").mockReturnValue(["fr-CA"]);
    renderEditor("en");
    const heading = await screen.findByRole("heading", {
      level: 1,
      name: "La Ronde de nuit, Human-Made Object",
    });
    expect(within(heading).getByText("La Ronde de nuit").getAttribute("lang")).toBe("fr");
    expect(heading.getAttribute("title")).toBe("La Ronde de nuit");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    const group = heading.closest("hgroup") as HTMLElement;
    expect(within(group).getByText("Editing")).toBeTruthy();
    expect(within(group).getByText("Human-Made Object")).toBeTruthy();
    expect(within(group).getByText(`Record ${ID}`)).toBeTruthy();
    await waitFor(() =>
      expect(document.title).toBe("Edit: La Ronde de nuit (Human-Made Object) – Laertes"),
    );
  });

  it("follows the draft as the title is edited", async () => {
    const doc = renderEditor("en");
    await screen.findByRole("heading", { level: 1, name: "The Night Watch, Human-Made Object" });
    act(() => {
      const contents = getPath(doc, "identified_by.content") as Y.Text[];
      contents[0]?.insert("The Night Watch".length, " (copy)");
    });
    await screen.findByRole("heading", {
      level: 1,
      name: "The Night Watch (copy), Human-Made Object",
    });
    await waitFor(() =>
      expect(document.title).toBe("Edit: The Night Watch (copy) (Human-Made Object) – Laertes"),
    );
  });

  it("falls back to the stored label of a record without names", async () => {
    renderEditor("en", { ...RECORD, identified_by: [] });
    await screen.findByRole("heading", { level: 1, name: "Stored label, Human-Made Object" });
    // The live draft has been read by now, too.
    expect(await rawLabel()).toBe("Stored label");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(
      "Stored label, Human-Made Object",
    );
  });

  it("says Untitled record when there is no label yet", async () => {
    renderEditor("en", { "@context": CONTEXT, id: RECORD_URI, type: "HumanMadeObject" });
    const heading = await screen.findByRole("heading", {
      level: 1,
      name: "Untitled record, Human-Made Object",
    });
    expect(heading.hasAttribute("title")).toBe(false);
    await waitFor(() =>
      expect(document.title).toBe("Edit: Untitled record (Human-Made Object) – Laertes"),
    );
  });
});

// -- Step 2.5: delete, backlinks, the deleted state and `?focus=` -------------------------------

function renderEditorAt(entry: string, routes_: Record<string, () => Response>) {
  const doc = hydrate(RECORD);
  mocked.live = liveDraft(doc);
  stubFetch({
    "GET /auth/me": () => Response.json(EDITOR),
    [`GET /api/records/${ID}`]: () =>
      Response.json(project(doc), {
        headers: { "X-Draft-Epoch": "3", "X-Label-Language": "en" },
      }),
    [`GET /api/records/${ID}/revisions`]: () =>
      Response.json([
        {
          version: 1,
          created_at: "2026-11-30T10:00:00Z",
          authors: [],
          published_by: EDITOR.id,
          summary: "",
        },
      ]),
    "GET /api/profiles/HumanMadeObject": () => Response.json(PROFILE),
    "GET /api/profiles/schema/HumanMadeObject": () =>
      Response.json(servedSchema("HumanMadeObject")),
    ...routes_,
  });
  const router = createMemoryRouter(routes, { initialEntries: [entry] });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <I18nextProvider i18n={createI18n(DEFAULT_LANGUAGE)}>
      <Suspense fallback={null}>
        <App router={router} queryClient={queryClient} />
      </Suspense>
    </I18nextProvider>,
  );
  return doc;
}

describe("EditorPage: delete and backlinks (Step 2.5)", () => {
  it("shows the deleted state on 410 and opens no draft", async () => {
    renderEditorAt(`/edit/${ID}`, {
      [`GET /api/records/${ID}`]: () =>
        Response.json(
          { code: "LAE-REC-002", path: `/api/records/${ID}`, params: {} },
          { status: 410 },
        ),
    });
    expect(await screen.findByTestId("deleted")).toBeTruthy();
    expect(screen.getByText("This record has been deleted. Its history is kept.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Revision history" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Delete record" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Show JSON-LD" })).toBeNull();
  });

  it("shows why a delete was refused, with the backlinks panel expanded", async () => {
    const user = userEvent.setup();
    let backlinkRequests = 0;
    renderEditorAt(`/edit/${ID}`, {
      [`DELETE /api/records/${ID}`]: () =>
        Response.json(
          {
            code: "LAE-REC-007",
            path: `/api/records/${ID}`,
            params: { total: 1, records: ["https://data.test/id/x"], vocabularies: [] },
          },
          { status: 409 },
        ),
      [`GET /api/records/${ID}/backlinks`]: () => {
        backlinkRequests += 1;
        return Response.json({ total: 0, predicates: [] });
      },
    });
    await user.click(await screen.findByRole("button", { name: "Delete record" }));
    await user.click(screen.getByRole("button", { name: "Delete" }));

    const refused = await screen.findByTestId("delete-refused");
    expect(refused.textContent).toContain("other records (1)");
    expect(document.activeElement).toBe(refused);
    const toggle = screen.getByRole("button", { name: /What refers to this record/ });
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    await waitFor(() => expect(backlinkRequests).toBeGreaterThan(0));
  });

  it("goes to the field named by ?focus=", async () => {
    renderEditorAt(`/edit/${ID}?focus=${encodeURIComponent("/identified_by/1/content")}`, {});
    const frame = await waitFor(() => {
      const found = document.querySelector<HTMLElement>('[data-slot="title"]');
      expect(found).not.toBeNull();
      return found;
    });
    await waitFor(() => expect(frame?.contains(document.activeElement)).toBe(true));
  });
});
