import { QueryClient } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Suspense } from "react";
import { I18nextProvider } from "react-i18next";
import { createMemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { EDITOR, errorResponse, type Routes, stubFetch } from "../../api/testing.ts";
import { App } from "../../app/App.tsx";
import { routes } from "../../app/routes.tsx";
import { createI18n, DEFAULT_LANGUAGE } from "../../i18n/index.ts";
import type { VocabBundle } from "../../vocab/useVocabBundle.ts";
import type { AdminValueSet, TermBody } from "./editing.ts";

const AAT = "http://vocab.getty.edu/aat/";
const PARTS = "vocab:person_name_parts";
const ENCODED = encodeURIComponent(PARTS);
const GIVEN = `${AAT}300404651`;
const MIDDLE = `${AAT}300404654`;
const FAMILY = `${AAT}300404652`;

const ADMIN = {
  ...EDITOR,
  roles: ["Editor", "Vocabulary Admin"],
  permissions: [...EDITOR.permissions, "manage_vocabularies"],
};

const BUNDLE: VocabBundle = {
  version: "v1",
  vocabularies: [
    {
      id: PARTS,
      version: 1,
      label: { en: "Name Parts" },
      mode: "enumerated",
      enforcement: "extensible",
      terms: [],
    },
  ],
  bindings: [
    {
      entity_class: "Person",
      property_path: "identified_by[Name].part[Name].classified_as",
      vocabulary_id: PARTS,
      enforcement: null,
      effective_enforcement: "extensible",
    },
  ],
};

function valueSet(order: string[] = [GIVEN, MIDDLE, FAMILY]): AdminValueSet {
  const labels: Record<string, string> = {
    [GIVEN]: "Given Name",
    [MIDDLE]: "Middle Name",
    [FAMILY]: "Family Name",
  };
  return {
    id: PARTS,
    version: 3,
    label: { en: "Name Parts" },
    scope_note: null,
    mode: "enumerated",
    enforcement: "extensible",
    rule: null,
    terms: order.map((uri) => ({
      uri,
      label: { en: labels[uri] ?? uri },
      scope_note: null,
      is_default: false,
      deprecated: false,
      flags: null,
      default_label: labels[uri] ?? uri,
    })),
    bindings: BUNDLE.bindings.map((binding) => ({
      entity_class: binding.entity_class,
      property_path: binding.property_path,
      vocabulary_id: binding.vocabulary_id,
      enforcement: binding.enforcement,
    })),
    members: 3,
    updated_at: "2026-11-30T10:00:00Z",
  };
}

function renderManager(api: Routes, user = ADMIN, path = `/admin/vocab?set=${PARTS}`) {
  const requests = stubFetch({
    "GET /auth/me": () => Response.json(user),
    "GET /api/vocab/bundle": () => Response.json(BUNDLE),
    [`GET /api/vocab/${ENCODED}`]: () => Response.json(valueSet()),
    [`GET /api/vocab/${ENCODED}/usage`]: () =>
      Response.json([
        { uri: GIVEN, count: 12 },
        { uri: MIDDLE, count: 0 },
        { uri: FAMILY, count: 1 },
      ]),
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

function titles(): string[] {
  return screen
    .getAllByTestId("vocab-term-title")
    .map((element) => element.firstChild?.textContent ?? "");
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("VocabManagerPage", () => {
  it("is refused without manage_vocabularies", async () => {
    renderManager({}, EDITOR);
    expect(await screen.findByRole("heading", { name: "Not allowed" })).toBeTruthy();
  });

  it("lists bindings by class and shows the chosen value set", async () => {
    renderManager({});
    const nav = await screen.findByRole("navigation", { name: "Bindings by class" });
    const person = await within(nav).findByRole("list", { name: "Person" });
    const link = within(person).getByRole("link", { name: /Name Parts/ });
    expect(link.getAttribute("aria-current")).toBe("page");
    expect(await screen.findByRole("heading", { level: 2, name: "Name Parts" })).toBeTruthy();
    expect(titles()).toEqual(["Given Name", "Middle Name", "Family Name"]);
    await waitFor(() =>
      expect(screen.getAllByTestId("vocab-term-usage").map((e) => e.textContent)).toEqual([
        "Used 12 times in published records",
        "Not used in published records",
        "Used 1 time in published records",
      ]),
    );
    const replace = screen.getByRole("button", { name: "Replace Across Records: Given Name" });
    expect((replace as HTMLButtonElement).disabled).toBe(false);
  });

  it("needs publish for Replace Across Records", async () => {
    renderManager({}, { ...ADMIN, permissions: ["edit_draft", "manage_vocabularies"] });
    const replace = await screen.findByRole("button", {
      name: "Replace Across Records: Given Name",
    });
    expect((replace as HTMLButtonElement).disabled).toBe(true);
  });

  it("stages Replace Across Records as a vocab_migrate batch and commits it", async () => {
    const user = userEvent.setup();
    const BATCH = "0190a3b2-0000-7000-8000-000000000001";
    const RECORD = "0190a3b2-0000-7000-8000-0000000000aa";
    const staged: unknown[] = [];
    const operation = {
      path: null,
      old_uris: [GIVEN],
      new: { id: FAMILY, type: null, label: "Family Name" },
      add_missing: false,
    };
    const { requests } = renderManager({
      "POST /api/batches/find-replace": async (request) => {
        staged.push(await request.json());
        return Response.json(
          {
            id: BATCH,
            kind: "vocab_migrate",
            status: "staged",
            created_by: ADMIN.id,
            created_at: "2026-12-03T10:00:00Z",
            committed_at: null,
            reverted_at: null,
            operation,
            records: [
              {
                record_id: RECORD,
                version_before: 2,
                paths: ["/identified_by/0/part/0/classified_as/0"],
              },
            ],
            selected: 1,
            active_drafts: [],
            committed: [],
            reverted: [],
          },
          { status: 201 },
        );
      },
      [`POST /api/batches/${BATCH}/commit`]: () =>
        Response.json({
          batch_id: BATCH,
          status: "committed",
          committed_at: "2026-12-03T10:01:00Z",
          written: [RECORD],
          refused: [],
          chunks: 1,
        }),
    });
    await user.click(
      await screen.findByRole("button", { name: "Replace Across Records: Given Name" }),
    );
    const dialog = await screen.findByRole("dialog", { name: "Replace Given Name across records" });
    await user.selectOptions(within(dialog).getByLabelText("Replacement"), FAMILY);
    await user.click(within(dialog).getByRole("button", { name: "Review" }));
    const review = await screen.findByRole("dialog", { name: "Review the batch edit" });
    expect(staged).toEqual([
      {
        selector: { uses: true },
        path: null,
        old_uri: GIVEN,
        new_uri: FAMILY,
        new_label: "Family Name",
        kind: "vocab_migrate",
      },
    ]);
    expect(within(review).getByTestId("batch-operation").textContent).toContain("in 1 record");
    await user.click(within(review).getByRole("button", { name: "Commit" }));
    expect((await within(review).findByTestId("batch-written")).textContent).toBe(
      "1 record was written (1 transaction).",
    );
    expect(requests.some((r) => r.url.endsWith(`/api/batches/${BATCH}/commit`))).toBe(true);
  });

  it("moves terms with Move up / Move down and saves the list", async () => {
    const user = userEvent.setup();
    const saved: TermBody[][] = [];
    renderManager({
      [`PUT /api/vocab/${ENCODED}/terms`]: async (request) => {
        const body = (await request.json()) as TermBody[];
        saved.push(body);
        return Response.json(valueSet(body.map((term) => term.uri)));
      },
    });
    const save = await screen.findByRole("button", { name: "Save terms" });
    expect((save as HTMLButtonElement).disabled).toBe(true);
    const up = screen.getByRole("button", { name: "Move up: Given Name" });
    expect((up as HTMLButtonElement).disabled).toBe(true);
    await user.click(screen.getByRole("button", { name: "Move down: Given Name" }));
    expect(titles()).toEqual(["Middle Name", "Given Name", "Family Name"]);
    await user.click(screen.getByRole("button", { name: "Move up: Family Name" }));
    expect(titles()).toEqual(["Middle Name", "Family Name", "Given Name"]);
    expect(screen.getByText("Unsaved changes.")).toBeTruthy();
    await user.click(save);
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]?.map((term) => term.uri)).toEqual([MIDDLE, FAMILY, GIVEN]);
    expect(saved[0]?.[0]).toEqual({
      uri: MIDDLE,
      label: { en: "Middle Name" },
      scope_note: null,
      is_default: false,
      deprecated: false,
      flags: null,
    });
  });

  it("deprecates a term and saves the enforcement", async () => {
    const user = userEvent.setup();
    const definitions: unknown[] = [];
    const terms: TermBody[][] = [];
    renderManager({
      [`PUT /api/vocab/${ENCODED}`]: async (request) => {
        definitions.push(await request.json());
        return Response.json({ ...valueSet(), enforcement: "strict" });
      },
      [`PUT /api/vocab/${ENCODED}/terms`]: async (request) => {
        terms.push((await request.json()) as TermBody[]);
        return Response.json(valueSet());
      },
    });
    await user.click(await screen.findByRole("checkbox", { name: "Deprecated: Middle Name" }));
    await user.click(screen.getByRole("button", { name: "Save terms" }));
    await waitFor(() => expect(terms).toHaveLength(1));
    expect(terms[0]?.[1]).toMatchObject({ uri: MIDDLE, deprecated: true });

    await user.selectOptions(screen.getByRole("combobox", { name: "Enforcement" }), "strict");
    await user.click(screen.getByRole("button", { name: "Save definition" }));
    await waitFor(() => expect(definitions).toHaveLength(1));
    expect(definitions[0]).toEqual({
      label: { en: "Name Parts" },
      scope_note: null,
      mode: "enumerated",
      enforcement: "strict",
      rule: null,
    });
    expect(await screen.findByText("Definition saved.")).toBeTruthy();
  });

  it("shows the problems of a refused definition", async () => {
    const user = userEvent.setup();
    renderManager({
      [`PUT /api/vocab/${ENCODED}`]: () =>
        errorResponse(422, "LAE-VOCAB-003", `/api/vocab/${ENCODED}`, {
          count: 1,
          problems: [{ path: "$.label", keyword: "required" }],
        }),
    });
    await user.click(await screen.findByRole("button", { name: "Save definition" }));
    expect(await screen.findByText("The value set was not saved. Problems found: 1.")).toBeTruthy();
    expect(screen.getByText("$.label: a required value is missing")).toBeTruthy();
  });

  it("edits a curated label language by language", async () => {
    const user = userEvent.setup();
    renderManager({});
    await user.click(await screen.findByRole("button", { name: "Labels: Given Name" }));
    const curated = screen.getByRole("group", { name: "Curated label" });
    const english = within(curated).getByRole("textbox", { name: "Curated label in English" });
    expect((english as HTMLInputElement).value).toBe("Given Name");
    await user.selectOptions(
      within(curated).getByRole("combobox", { name: "Add a language to Curated label" }),
      "fr",
    );
    await user.type(
      within(curated).getByRole("textbox", { name: "Curated label in French" }),
      "Prénom",
    );
    expect(
      within(curated).getByRole("button", { name: "fr (French)" }).getAttribute("aria-pressed"),
    ).toBe("true");
    await user.click(within(curated).getByRole("button", { name: "en (English)" }));
    expect(
      (
        within(curated).getByRole("textbox", {
          name: "Curated label in English",
        }) as HTMLInputElement
      ).value,
    ).toBe("Given Name");
    expect(screen.getByText("Unsaved changes.")).toBeTruthy();
  });
});
