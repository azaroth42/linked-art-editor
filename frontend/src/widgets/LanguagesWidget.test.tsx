import { cleanup, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as Y from "yjs";

import { stubFetch } from "../api/testing.ts";
import { hydrate } from "../crdt/hydrate.ts";
import { recordMap } from "../crdt/project.ts";
import { stubLocaleFetch } from "../i18n/testing.ts";
import { LanguagesWidget } from "./LanguagesWidget.tsx";
import { ENGLISH, FRENCH, ORIGIN, projected, RECORD_URI, renderWidget, slot } from "./testing.tsx";

// Issue #204: the languages of a text, references to AAT language concepts.

const LANGUAGES = slot({
  id: "language",
  label: { en: "Languages" },
  path: "language",
  widget: "language",
});
const LUX_LATIN = "https://lux.collections.yale.edu/data/concept/ddd29579";

function text(content: Record<string, unknown> = {}): Y.Doc {
  return hydrate({ id: RECORD_URI, type: "LinguisticObject", ...content });
}

beforeEach(() => {
  stubLocaleFetch();
  stubFetch({});
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("LanguagesWidget (issue #204)", () => {
  it("adds an AAT language by name, by keyboard, in one undo step", async () => {
    const user = userEvent.setup();
    const doc = text();
    const undo = new Y.UndoManager(recordMap(doc), { trackedOrigins: new Set([ORIGIN]) });
    renderWidget(<LanguagesWidget slot={LANGUAGES} base={null} />, doc, {
      recordClass: "LinguisticObject",
    });
    const add = await screen.findByRole("button", { name: "Add to Languages" });
    expect((add as HTMLButtonElement).disabled).toBe(true);
    await user.selectOptions(screen.getByLabelText("Language to add to Languages"), "French");
    add.focus();
    await user.keyboard("{Enter}");
    expect(projected(doc).language).toEqual([{ id: FRENCH, type: "Language" }]);
    expect(undo.undoStack).toHaveLength(1);
    // A language already present is not offered again.
    expect(screen.queryByRole("option", { name: "French" })).toBeNull();
    expect(screen.getByRole("button", { name: "Remove French" })).toBeTruthy();
  });

  it("keeps a language outside the table and removes one", async () => {
    const user = userEvent.setup();
    const doc = text({
      language: [
        { id: ENGLISH, type: "Language", _label: "English" },
        { id: LUX_LATIN, type: "Language", _label: "Latin" },
      ],
    });
    const before = projected(doc);
    renderWidget(<LanguagesWidget slot={LANGUAGES} base={null} />, doc, {
      recordClass: "LinguisticObject",
    });
    expect(await screen.findByRole("button", { name: "Remove Latin" })).toBeTruthy();
    expect(projected(doc)).toEqual(before);
    await user.click(screen.getByRole("button", { name: "Remove English" }));
    expect(projected(doc).language).toEqual([{ id: LUX_LATIN, type: "Language", _label: "Latin" }]);
  });
});
