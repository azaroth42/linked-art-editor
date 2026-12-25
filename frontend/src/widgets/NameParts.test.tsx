import { cleanup, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as Y from "yjs";

import type { BundleVocabulary, VocabBundle } from "../api/hooks/editing.ts";
import { hydrate } from "../crdt/hydrate.ts";
import { recordMap } from "../crdt/project.ts";
import { stubLocaleFetch } from "../i18n/testing.ts";
import { LangTextWidget } from "./LangTextWidget.tsx";
import { StatementWidget } from "./StatementWidget.tsx";
import {
  AAT,
  BUNDLE,
  draft,
  ORIGIN,
  PRIMARY_NAME,
  projected,
  RECORD_URI,
  renderWidget,
  slot,
} from "./testing.tsx";

const GIVEN = `${AAT}300404651`;
const FAMILY = `${AAT}300404652`;
const LUX_FAMILY = "https://lux.collections.yale.edu/data/concept/family-name";

function term(uri: string, label: string) {
  return { uri, label: { en: label }, default_label: label, is_default: false, deprecated: false };
}

const PARTS: BundleVocabulary = {
  id: "vocab:person_name_parts",
  version: 1,
  label: { en: "Name parts" },
  mode: "enumerated",
  enforcement: "extensible",
  terms: [term(GIVEN, "Given Name"), term(FAMILY, "Family Name")],
};
const PERSON_BUNDLE: VocabBundle = {
  ...BUNDLE,
  vocabularies: [...BUNDLE.vocabularies, PARTS],
  bindings: [
    ...BUNDLE.bindings,
    {
      entity_class: "Person",
      property_path: "identified_by[Name].part[Name].classified_as",
      vocabulary_id: PARTS.id,
      enforcement: null,
      effective_enforcement: "extensible",
    },
  ],
};

const NAMES = slot({
  id: "names",
  label: { en: "Names" },
  path: "identified_by[Name]",
  widget: "langtext",
});

/** A `Person` draft with `content` merged in. */
function person(content: Record<string, unknown> = {}): Y.Doc {
  return hydrate({ id: RECORD_URI, type: "Person", ...content });
}

function render(doc: Y.Doc, recordClass = "Person") {
  return renderWidget(<LangTextWidget slot={NAMES} base={null} />, doc, {
    recordClass,
    bundle: PERSON_BUNDLE,
  });
}

beforeEach(stubLocaleFetch);
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("NameParts", () => {
  it("adds typed parts to a person's name, one undo step each, and removes one", async () => {
    const user = userEvent.setup();
    const doc = person({
      identified_by: [
        {
          type: "Name",
          content: "Elena Iarskaia-Smirnova",
          classified_as: [{ id: PRIMARY_NAME, type: "Type" }],
        },
      ],
    });
    const undo = new Y.UndoManager(recordMap(doc), { trackedOrigins: new Set([ORIGIN]) });
    render(doc);
    const parts = await screen.findByRole("group", { name: "Name parts of Names 1" });
    const add = within(parts).getByRole("button", { name: "Add name part to Names 1" });
    await user.click(add);
    expect(undo.undoStack).toHaveLength(1);
    undo.stopCapturing();
    await user.type(within(parts).getByLabelText("Part 1 of Names 1"), "Elena");
    await user.selectOptions(within(parts).getByLabelText("Type of Part 1 of Names 1"), GIVEN);
    await user.click(add);
    await user.type(within(parts).getByLabelText("Part 2 of Names 1"), "Iarskaia-Smirnova");
    await user.selectOptions(within(parts).getByLabelText("Type of Part 2 of Names 1"), FAMILY);

    const name = () => (projected(doc).identified_by as Record<string, unknown>[])[0];
    expect(name()).toEqual({
      type: "Name",
      id: "<node>",
      content: "Elena Iarskaia-Smirnova",
      classified_as: [{ id: PRIMARY_NAME, type: "Type" }],
      part: [
        {
          type: "Name",
          id: "<node>",
          content: "Elena",
          classified_as: [{ id: GIVEN, type: "Type" }],
        },
        {
          type: "Name",
          id: "<node>",
          content: "Iarskaia-Smirnova",
          classified_as: [{ id: FAMILY, type: "Type" }],
        },
      ],
    });

    await user.click(within(parts).getByRole("button", { name: "Remove Part 1 of Names 1" }));
    expect((name()?.part as { content: string }[]).map((part) => part.content)).toEqual([
      "Iarskaia-Smirnova",
    ]);
  });

  it("shows LUX's own part type as the term it stands for, and replaces it with another choice", async () => {
    const user = userEvent.setup();
    const doc = person({
      identified_by: [
        {
          type: "Name",
          content: "Rembrandt van Rijn (1606-1669)",
          part: [
            {
              type: "Name",
              content: "Rembrandt van Rijn",
              classified_as: [
                {
                  id: LUX_FAMILY,
                  type: "Type",
                  _label: "Family Name",
                  equivalent: [{ id: FAMILY, type: "Type" }],
                },
              ],
            },
          ],
        },
      ],
    });
    const before = projected(doc);
    render(doc);
    const select = await screen.findByLabelText("Type of Part 1 of Names 1");
    // Contract 1.19c §3, place 25: the select shows the term; the record keeps LUX's address.
    expect(select).toHaveProperty("value", FAMILY);
    expect(screen.getByLabelText("Part 1 of Names 1")).toHaveProperty(
      "value",
      "Rembrandt van Rijn",
    );
    expect(projected(doc)).toEqual(before);
    await user.selectOptions(select, FAMILY);
    expect(projected(doc)).toEqual(before);
    await user.selectOptions(select, GIVEN);
    const [name] = projected(doc).identified_by as { part: { classified_as: object[] }[] }[];
    expect(name?.part[0]?.classified_as).toEqual([{ id: GIVEN, type: "Type" }]);
  });

  it("offers no parts where none are bound and the names have none, but shows parts that exist", async () => {
    const doc = draft({
      identified_by: [
        { type: "Name", content: "Mona Lisa" },
        { type: "Name", content: "La Gioconda", part: [{ type: "Name", content: "Gioconda" }] },
      ],
    });
    render(doc, "HumanMadeObject");
    await screen.findByLabelText("Names 1");
    expect(screen.queryByRole("group", { name: "Name parts of Names 1" })).toBeNull();
    const shown = screen.getByRole("group", { name: "Name parts of Names 2" });
    expect(within(shown).getByLabelText("Part 1 of Names 2")).toHaveProperty("value", "Gioconda");
  });

  it("gives statements no parts", async () => {
    const doc = person({
      referred_to_by: [{ type: "LinguisticObject", content: "A painter." }],
    });
    const statements = slot({
      id: "description",
      path: "referred_to_by[LinguisticObject]",
      widget: "statement",
    });
    renderWidget(<StatementWidget slot={statements} base={null} />, doc, {
      recordClass: "Person",
      bundle: PERSON_BUNDLE,
    });
    await screen.findByLabelText("Description 1");
    expect(screen.queryByText(/^Name parts/)).toBeNull();
  });
});
