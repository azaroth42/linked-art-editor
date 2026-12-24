import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type * as Y from "yjs";

import { type Routes, stubFetch } from "../api/testing.ts";
import { hydrate } from "../crdt/hydrate.ts";
import { EntityRefAutocomplete } from "./EntityRefAutocomplete.tsx";
import { LanguageSelect } from "./LanguageSelect.tsx";
import {
  AAT,
  ALTERNATE_TITLE,
  BUNDLE,
  ENGLISH,
  FRENCH,
  optionReady,
  PRIMARY_NAME,
  projected,
  RECORD_URI,
  renderWidget,
  slot,
} from "./testing.tsx";
import { TermSelect } from "./TermSelect.tsx";
import { UrlReferenceField } from "./UrlReferenceField.tsx";
import { findVocabulary, TYPE_FIELD } from "./vocab.ts";

// An editor must see every reference a record holds, each as itself, and an edit must never drop
// one it did not show (issue #346).

const BASE = "https://data.test/id/";
const LEARNING = `${BASE}01a2a4c4-0af4-7464-a5cb-fd3cf8aaf6e3`;
const COGNITION = `${BASE}01a2a4c6-8468-720b-abc3-1a1b7c4c4e3c`;
const DELETED = `${BASE}01a2a4c6-8468-720b-abc3-000000000000`;
const OUTSIDE = "https://elsewhere.test/data/concept/af07aba1";
const OUTSIDE_2 = "https://elsewhere.test/data/concept/bbbbbbbb";
const BONE = `${AAT}300011798`;

const FACTS = "GET /api/vocab/entity-labels";
const BROADER = slot({
  id: "broader",
  label: { en: "Broader Concepts" },
  path: "broader",
  widget: "entity_ref",
  allowed_classes: ["Type"],
});
const LABELS = new Map([
  [LEARNING, "Learning, Psychology of"],
  [COGNITION, "Cognition"],
  [BONE, "bone"],
]);

const type = (id: string) => ({ id, type: "Type" });

function concept(broader: unknown): Y.Doc {
  return hydrate({ id: RECORD_URI, type: "Type", broader } as never);
}

/** Render the field and return the text of its rows once the unresolved ones are settled. */
async function rowsOf(doc: Y.Doc, routes: Routes = { [FACTS]: () => Response.json([]) }) {
  stubFetch(routes);
  renderWidget(<EntityRefAutocomplete slot={BROADER} base={null} />, doc, { refLabels: LABELS });
  const list = await screen.findByRole("list", { name: "Broader Concepts values" });
  return within(list).getAllByRole("listitem");
}

beforeEach(() => stubFetch({}));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("the references of a field", () => {
  it("are all shown in order, each with its own label and address", async () => {
    const doc = concept([type(LEARNING), type(OUTSIDE), type(COGNITION)]);
    const [learning, outside, cognition, ...rest] = await rowsOf(doc);
    expect(rest).toEqual([]);
    // Each address is in the row of the reference it belongs to, and is a link to it.
    for (const [row, name, uri] of [
      [learning, "Learning, Psychology of", LEARNING],
      [cognition, "Cognition", COGNITION],
    ] as const) {
      expect(within(row as HTMLElement).getByText(name)).toBeTruthy();
      expect(
        within(row as HTMLElement)
          .getByRole("link", { name: new RegExp(uri) })
          .getAttribute("href"),
      ).toBe(uri);
      expect(within(row as HTMLElement).queryByText("Not known here")).toBeNull();
    }
    const link = within(outside as HTMLElement).getByRole("link", { name: new RegExp(OUTSIDE) });
    expect(link.getAttribute("href")).toBe(OUTSIDE);
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
    expect(await within(outside as HTMLElement).findByText("Not known here")).toBeTruthy();
  });

  it.each([
    ["first", [OUTSIDE, LEARNING, COGNITION]],
    ["last", [LEARNING, COGNITION, OUTSIDE]],
    ["twice", [OUTSIDE, LEARNING, OUTSIDE_2]],
    ["repeated", [LEARNING, OUTSIDE, OUTSIDE, LEARNING]],
    ["deleted here", [DELETED, BONE, COGNITION]],
  ])("are in order when an unresolved one is %s", async (_, uris) => {
    const rows = await rowsOf(concept(uris.map(type)));
    expect(rows).toHaveLength(uris.length);
    uris.forEach((uri, index) => {
      expect(rows[index]?.textContent).toContain(uri);
      expect(rows[index]?.textContent).toContain(LABELS.get(uri) ?? uri);
    });
  });

  it("removes exactly the unresolved one that was asked for", async () => {
    const user = userEvent.setup();
    const doc = concept([type(LEARNING), type(OUTSIDE), type(COGNITION)]);
    await rowsOf(doc);
    await user.click(screen.getByRole("button", { name: `Remove ${OUTSIDE}` }));
    expect(projected(doc).broader).toEqual([type(LEARNING), type(COGNITION)]);
  });

  it("names one the server knows although the loaded record did not", async () => {
    // Pasted as a web address in this session, or added by someone else.
    const rows = await rowsOf(concept([type(OUTSIDE)]), {
      [FACTS]: () =>
        Response.json([
          { uri: OUTSIDE, type: "Type", label: "Memory", vocab_ids: [], metatype_uris: [] },
        ]),
    });
    expect(await within(rows[0] as HTMLElement).findByText("Memory")).toBeTruthy();
    expect(screen.queryByText("Not known here")).toBeNull();
  });

  it("does not say a reference is unknown when the server could not be asked", async () => {
    const rows = await rowsOf(concept([type(OUTSIDE)]), {
      [FACTS]: () => new Response(null, { status: 500 }),
    });
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(rows[0]?.textContent).toContain(OUTSIDE);
    expect(screen.queryByText("Not known here")).toBeNull();
  });

  it("never shows the internal address of a thing described in the record itself", async () => {
    const rows = await rowsOf(
      concept([
        { type: "Type", _label: "Only a label" },
        { type: "Type", identified_by: [{ type: "Name", content: "Named inside" }] },
        { type: "Type" },
      ]),
    );
    expect(rows).toHaveLength(3);
    expect(rows[0]?.textContent).toContain("Only a label");
    expect(rows[1]?.textContent).toContain("Named inside");
    expect(rows[2]?.textContent).toContain("Unnamed");
    for (const row of rows) {
      expect(row.textContent).not.toContain("/node/");
      expect(row.textContent).toContain("Described in this record");
    }
  });

  it("shows a value that is not a reference, which can be removed", async () => {
    const user = userEvent.setup();
    const doc = concept([type(LEARNING), "http://plain.test/text", type(COGNITION)]);
    const rows = await rowsOf(doc);
    expect(rows).toHaveLength(3);
    expect(rows[1]?.textContent).toContain('"http://plain.test/text"');
    await user.click(within(rows[1] as HTMLElement).getByRole("button", { name: /^Remove / }));
    expect(projected(doc).broader).toEqual([type(LEARNING), type(COGNITION)]);
  });

  it("does not link to an address that is not a web address", async () => {
    const rows = await rowsOf(concept([type("javascript:alert(1)")]));
    expect(rows[0]?.textContent).toContain("javascript:alert(1)");
    expect(screen.queryByRole("link")).toBeNull();
  });
});

const TYPE_LABEL = "Type";
const LANGUAGE_LABEL = "Language";
const ADDRESS_LABEL = "Address";
const ADDRESSES = "access_point";
const DIGITAL = "DigitalObject";

describe("a select that shows one of several references", () => {
  const titleTypes = findVocabulary(BUNDLE, "vocab:work_title_types");
  const LUX_ENGLISH = `${BASE}01a2a4c9-eccf-7333-9170-b426c7bf45cb`;

  function typeSelect(doc: Y.Doc, claim: (() => boolean) | null = null) {
    renderWidget(
      <TermSelect
        label={TYPE_LABEL}
        vocabulary={titleTypes}
        base={null}
        claim={claim}
        {...TYPE_FIELD}
      />,
      doc,
      { refLabels: LABELS },
    );
  }

  it("keeps the other languages of a text when one is changed, and shows them", async () => {
    const user = userEvent.setup();
    const language = (id: string) => ({ id, type: "Language" });
    const doc = hydrate({
      id: RECORD_URI,
      type: "LinguisticObject",
      language: [language(ENGLISH), language(LUX_ENGLISH)],
    });
    renderWidget(<LanguageSelect label={LANGUAGE_LABEL} base={null} />, doc, {
      refLabels: new Map([[LUX_ENGLISH, "Middle English"]]),
    });
    const others = await screen.findByRole("list", { name: "Also in Language" });
    expect(within(others).getByText("Middle English")).toBeTruthy();
    await optionReady(screen.getByLabelText("Language"), "French");
    await user.selectOptions(screen.getByLabelText("Language"), "French");
    expect(projected(doc).language).toEqual([language(FRENCH), language(LUX_ENGLISH)]);
    await user.click(screen.getByRole("button", { name: "Remove Middle English" }));
    expect(projected(doc).language).toEqual([language(FRENCH)]);
  });

  it("keeps the other types it claims when one is changed, and shows them", async () => {
    const user = userEvent.setup();
    const doc = hydrate({
      id: RECORD_URI,
      type: "Name",
      classified_as: [type(PRIMARY_NAME), type(BONE)],
    });
    typeSelect(doc, () => true);
    const others = await screen.findByRole("list", { name: "Also in Type" });
    expect(within(others).getByText("bone")).toBeTruthy();
    await optionReady(screen.getByLabelText("Type"), "Alternate Title");
    await user.selectOptions(screen.getByLabelText("Type"), "Alternate Title");
    expect(projected(doc).classified_as).toEqual([type(ALTERNATE_TITLE), type(BONE)]);
  });

  it("shows the types its Value Set does not have", async () => {
    const doc = hydrate({ id: RECORD_URI, type: "Name", classified_as: [type(BONE)] });
    typeSelect(doc);
    expect(await screen.findByLabelText("Type")).toHaveProperty("value", "");
    const others = screen.getByRole("list", { name: "Also in Type" });
    expect(within(others).getByText("bone")).toBeTruthy();
  });

  it("shows the further addresses of a web address field", async () => {
    const doc = hydrate({
      id: RECORD_URI,
      type: "DigitalObject",
      access_point: [
        { id: OUTSIDE, type: "DigitalObject" },
        { id: OUTSIDE_2, type: "DigitalObject" },
      ],
    });
    renderWidget(
      <UrlReferenceField
        label={ADDRESS_LABEL}
        base={null}
        property={ADDRESSES}
        referenceType={DIGITAL}
      />,
      doc,
    );
    const others = await screen.findByRole("list", { name: "Also in Address" });
    await waitFor(() => expect(others.textContent).toContain(OUTSIDE_2));
    expect(others.textContent).not.toContain(OUTSIDE);
  });
});
