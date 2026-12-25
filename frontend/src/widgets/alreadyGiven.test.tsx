import { cleanup, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type * as Y from "yjs";

import { type Routes, stubFetch } from "../api/testing.ts";
import { hydrate } from "../crdt/hydrate.ts";
import { listEntries } from "../crdt/paths.ts";
import { EntityRefAutocomplete } from "./EntityRefAutocomplete.tsx";
import { LanguagesWidget } from "./LanguagesWidget.tsx";
import {
  AAT,
  ALTERNATE_TITLE,
  BUNDLE,
  ENGLISH,
  FRENCH,
  PRIMARY_NAME,
  projected,
  RECORD_URI,
  renderWidget,
  slot,
} from "./testing.tsx";
import { TermSelect } from "./TermSelect.tsx";
import { findVocabulary, TYPE_FIELD } from "./vocab.ts";

// Issue #359: no picker adds a classification that is already there, counting a local record of an
// external concept and that concept as the same.

const PREFERRED_TERMS = "https://data.test/id/01a2a3e7-fb04-75fb-8ff6-b44cf2ebd645";
const LOCAL_2 = "https://data.test/id/01a2a3e7-fb04-75fb-8ff6-b44cf2ebd646";
const LABEL = "Type";
const TITLE_TYPES = findVocabulary(BUNDLE, "vocab:work_title_types");
const LANGUAGES = slot({ id: "language", path: "language", widget: "language" });
const LABELS = new Map([[PREFERRED_TERMS, "preferred terms"]]);
const type = (id: string) => ({ id, type: "Type" });

/** `GET /api/vocab/entity-labels` for what `known` lists, as the server answers. */
function facts(known: Record<string, string[]>): Routes {
  return {
    "GET /api/vocab/entity-labels": (request) =>
      Response.json(
        new URL(request.url).searchParams
          .getAll("uri")
          .filter((uri) => uri in known)
          .map((uri) => ({
            uri,
            type: "Type",
            label: LABELS.get(uri) ?? uri,
            vocab_ids: [],
            metatype_uris: [],
            equivalents: known[uri],
          })),
      ),
  };
}
const LOCAL_COPY = facts({ [PREFERRED_TERMS]: [PRIMARY_NAME] });

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("the type of a name", () => {
  function render(...types: { id: string; type: string }[]): Y.Doc {
    const doc = hydrate({
      id: RECORD_URI,
      type: "HumanMadeObject",
      identified_by: [{ type: "Name", content: "Untitled", classified_as: types }],
    });
    const base = listEntries(doc, "identified_by[Name]")[0]?.[1] ?? null;
    renderWidget(
      <TermSelect
        label={LABEL}
        vocabulary={TITLE_TYPES}
        base={base}
        property={TYPE_FIELD.property}
        referenceType={TYPE_FIELD.referenceType}
      />,
      doc,
      { refLabels: LABELS },
    );
    return doc;
  }
  const typesOf = (doc: Y.Doc) =>
    (projected(doc).identified_by as { classified_as: unknown }[])[0]?.classified_as;
  const option = (name: string) => screen.findByRole<HTMLOptionElement>("option", { name });

  it("shows a local record of Primary Name as Primary Name, and keeps it (contract 1.19c)", async () => {
    const user = userEvent.setup();
    stubFetch(LOCAL_COPY);
    const doc = render(type(PREFERRED_TERMS));
    const select = await screen.findByLabelText<HTMLSelectElement>("Type");
    await waitFor(() => expect(select.value).toBe(PRIMARY_NAME));
    // Choosing what is shown writes nothing; another choice replaces it.
    await user.selectOptions(select, await option("Primary Name"));
    expect(typesOf(doc)).toEqual([type(PREFERRED_TERMS)]);
    await user.selectOptions(select, await option("Alternate Title"));
    expect(typesOf(doc)).toEqual([type(ALTERNATE_TITLE)]);
  });

  it("cannot be Primary Name when another value is a local record of it", async () => {
    const user = userEvent.setup();
    stubFetch(LOCAL_COPY);
    const doc = render(type(ALTERNATE_TITLE), type(PREFERRED_TERMS));
    const primary = await option("Primary Name (already added as preferred terms)");
    expect(primary.disabled).toBe(true);
    await user.selectOptions(screen.getByLabelText("Type"), primary);
    expect(typesOf(doc)).toEqual([type(ALTERNATE_TITLE), type(PREFERRED_TERMS)]);
  });

  it("can be again once the other is removed", async () => {
    const user = userEvent.setup();
    stubFetch(LOCAL_COPY);
    const doc = render(type(ALTERNATE_TITLE), type(PREFERRED_TERMS));
    await option("Primary Name (already added as preferred terms)");
    await user.click(screen.getByRole("button", { name: "Remove preferred terms" }));
    await user.selectOptions(screen.getByLabelText("Type"), await option("Primary Name"));
    expect(typesOf(doc)).toEqual([type(PRIMARY_NAME)]);
  });

  it("shows a record that has both, and lets either go", async () => {
    const user = userEvent.setup();
    stubFetch(LOCAL_COPY);
    const doc = render(type(PRIMARY_NAME), type(PREFERRED_TERMS));
    expect(await screen.findByRole("button", { name: "Remove preferred terms" })).toBeTruthy();
    expect(screen.getByLabelText<HTMLSelectElement>("Type").value).toBe(PRIMARY_NAME);
    expect(typesOf(doc)).toEqual([type(PRIMARY_NAME), type(PREFERRED_TERMS)]);
    await user.click(screen.getByRole("button", { name: "Remove preferred terms" }));
    expect(typesOf(doc)).toEqual([type(PRIMARY_NAME)]);
  });

  it("compares addresses only while nothing is known of the equivalents", async () => {
    stubFetch({});
    render(type(PREFERRED_TERMS));
    // Not while it is being asked, but when the server does not say.
    const primary = await option("Primary Name");
    await waitFor(() => expect(primary.disabled).toBe(false));
  });
});

describe("a searched reference", () => {
  const hit = (id: string, label: string) => ({
    id,
    label,
    type: "Type",
    context: null,
    source: "local",
  });
  const search = (...hits: object[]): Routes => ({
    "GET /api/search/autocomplete": () => Response.json(hits),
  });
  const field = (path: string) =>
    slot({ id: "types", path, widget: "entity_ref", allowed_classes: ["Type"] });
  const TYPES = field("classified_as");
  const BROADER = field("broader");
  const doc = (path: string, id: string) =>
    hydrate({ id: RECORD_URI, type: "HumanMadeObject", [path]: [type(id)] } as never);

  it("is not added when the list has the same concept", async () => {
    const user = userEvent.setup();
    stubFetch({
      ...facts({ [PREFERRED_TERMS]: [PRIMARY_NAME], [LOCAL_2]: [PRIMARY_NAME] }),
      ...search(hit(PRIMARY_NAME, "preferred terms"), hit(LOCAL_2, "main names"), hit(FRENCH, "x")),
    });
    const held = doc("classified_as", PREFERRED_TERMS);
    renderWidget(<EntityRefAutocomplete slot={TYPES} base={null} />, held, {
      refLabels: LABELS,
    });
    await user.type(await screen.findByRole("combobox"), "names");
    const other = await screen.findByRole("option", { name: /^x/ });
    const same = screen.getByRole("option", { name: /^preferred terms/ });
    const shared = screen.getByRole("option", { name: /^main names/ });
    for (const option of [same, shared]) {
      expect(option.getAttribute("aria-disabled")).toBe("true");
      expect(option.textContent).toContain("already added as preferred terms");
      await user.click(option);
    }
    expect(projected(held).classified_as).toEqual([type(PREFERRED_TERMS)]);
    await user.click(other);
    expect(projected(held).classified_as).toHaveLength(2);
  });

  it("is not linked to by its web address either", async () => {
    const user = userEvent.setup();
    stubFetch(LOCAL_COPY);
    const held = doc("classified_as", PREFERRED_TERMS);
    renderWidget(<EntityRefAutocomplete slot={TYPES} base={null} />, held, {
      refLabels: LABELS,
    });
    await user.click(await screen.findByRole("combobox"));
    await user.paste(PRIMARY_NAME);
    const option = await screen.findByRole("option");
    expect(option.textContent).toContain("already added as preferred terms");
    await user.keyboard("{ArrowDown}{Enter}");
    expect(projected(held).classified_as).toEqual([type(PREFERRED_TERMS)]);
  });

  it("may be both a local concept and the authority's where that has a meaning", async () => {
    const user = userEvent.setup();
    const requests = stubFetch({
      ...LOCAL_COPY,
      ...search(hit(PRIMARY_NAME, "preferred terms"), hit(PREFERRED_TERMS, "preferred terms")),
    });
    const held = doc("broader", PREFERRED_TERMS);
    renderWidget(<EntityRefAutocomplete slot={BROADER} base={null} />, held, {
      refLabels: LABELS,
    });
    await user.type(await screen.findByRole("combobox"), "terms");
    const [authority, local] = await screen.findAllByRole("option", { name: /^preferred terms/ });
    expect(local?.textContent).toContain("already added");
    expect(authority?.hasAttribute("aria-disabled")).toBe(false);
    await user.click(authority as HTMLElement);
    expect(projected(held).broader).toHaveLength(2);
    expect(requests.some(({ url }) => url.includes("entity-labels"))).toBe(false);
  });
});

describe("the languages of a text", () => {
  it("does not add the AAT language of a local one", async () => {
    const local = `${AAT}local-english`;
    stubFetch(facts({ [local]: [ENGLISH] }));
    const doc = hydrate({
      id: RECORD_URI,
      type: "LinguisticObject",
      language: [{ id: local, type: "Language", _label: "Anglais" }],
    });
    renderWidget(<LanguagesWidget slot={LANGUAGES} base={null} />, doc);
    const name = "English (already added as Anglais)";
    await waitFor(() =>
      expect(screen.getByRole<HTMLOptionElement>("option", { name }).disabled).toBe(true),
    );
    expect(screen.getByRole<HTMLOptionElement>("option", { name: "French" }).disabled).toBe(false);
  });
});
