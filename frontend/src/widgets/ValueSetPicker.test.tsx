import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch } from "../api/testing.ts";
import { type BundleVocabulary, CLASSIFIED_AS } from "../vocab/useVocabBundle.ts";
import type { PickerTerm, PickerValue } from "./pickerTerms.ts";
import { AAT, draft, renderWidget } from "./testing.tsx";
import { ValueSetPicker } from "./ValueSetPicker.tsx";
import type { Reference } from "./vocab.ts";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function term(uri: string, label: string, extra: Record<string, unknown> = {}) {
  return {
    uri,
    label: { en: label },
    default_label: label,
    is_default: false,
    deprecated: false,
    ...extra,
  };
}

const SMALL: BundleVocabulary = {
  id: "vocab:sides",
  version: 1,
  label: { en: "Sides" },
  mode: "enumerated",
  enforcement: "extensible",
  terms: [
    term(`${AAT}1`, "recto", { scope_note: { en: "The front of a sheet." } }),
    term(`${AAT}2`, "verso"),
    term(`${AAT}3`, "edge", { deprecated: true }),
  ],
};

const LARGE: BundleVocabulary = {
  ...SMALL,
  id: "vocab:units",
  terms: ["inches", "feet", "yards", "miles", "millimetres", "centimetres", "metres"].map(
    (label, index) => term(`${AAT}u${String(index)}`, label),
  ),
};

const FEMALE = `${AAT}300189557`;
const MALE = `${AAT}300189559`;
const NONBINARY = `${AAT}300456789`;
const GENDER: BundleVocabulary = {
  id: "vocab:gender",
  version: 1,
  label: { en: "Gender" },
  mode: "rule",
  enforcement: "extensible",
  rule: { metatype_uris: [`${AAT}300055147`], broader_roots: [], exclusions: [], classes: [] },
  terms: [
    term(FEMALE, "female", { scope_note: { en: "Of the female sex." } }),
    term(MALE, "male", { deprecated: true }),
  ],
};

/** The picker over local state, as a card holds it. */
function Harness({
  vocabulary,
  initial = [],
  elsewhere = [],
}: {
  vocabulary: BundleVocabulary;
  initial?: PickerValue[];
  /** What the list holds that another card shows. */
  elsewhere?: Reference[];
}) {
  const [values, setValues] = useState<PickerValue[]>(initial);
  const add = (picked: PickerTerm) =>
    setValues((current) => [
      ...current,
      {
        key: picked.uri,
        id: picked.uri,
        name: picked.label,
        scopeNote: picked.scopeNote,
        deprecated: false,
      },
    ]);
  const remove = (removed: PickerValue[]) =>
    setValues((current) => current.filter((value) => !removed.includes(value)));
  return (
    <>
      <ValueSetPicker
        label={vocabulary.label.en ?? ""}
        vocabulary={vocabulary}
        values={values}
        path={CLASSIFIED_AS}
        held={[
          ...values.map(({ id, name }) => ({ id, type: null, label: name, metatypes: [] })),
          ...elsewhere,
        ]}
        disabled={false}
        onAdd={add}
        onRemove={remove}
      />
      <output data-testid="values">{values.map((value) => value.id).join(" ")}</output>
    </>
  );
}

const valuesOf = () => screen.getByTestId("values").textContent;

describe("ValueSetPicker, enumerated", () => {
  it("shows up to six terms as pills worked by arrow keys and Enter", async () => {
    const user = userEvent.setup();
    stubFetch({});
    renderWidget(<Harness vocabulary={SMALL} />, draft());
    const group = await screen.findByRole("list", { name: "Sides terms" });
    const pills = within(group).getAllByRole("button");
    // The deprecated term is not offered.
    expect(pills.map((pill) => pill.textContent)).toEqual(["recto", "verso"]);
    // One tab stop; the scope note on hover and as the description.
    expect(pills.map((pill) => pill.tabIndex)).toEqual([0, -1]);
    expect(pills[0]?.title).toBe("The front of a sheet.");
    const describedBy = pills[0]?.getAttribute("aria-describedby") ?? "";
    expect(document.getElementById(describedBy)?.textContent).toBe("The front of a sheet.");

    await user.tab();
    expect(document.activeElement).toBe(pills[0]);
    await user.keyboard("{ArrowRight}");
    expect(document.activeElement).toBe(pills[1]);
    await user.keyboard("{Enter}");
    expect(valuesOf()).toBe(`${AAT}2`);
    expect(pills[1]?.getAttribute("aria-pressed")).toBe("true");
    await user.keyboard("{ArrowRight}");
    expect(document.activeElement).toBe(pills[0]);
    await user.keyboard("{ArrowLeft}{Delete}");
    expect(valuesOf()).toBe("");
  });

  it("renders a deprecated value with a badge and lets it go", async () => {
    const user = userEvent.setup();
    stubFetch({});
    const edge = { key: "e", id: `${AAT}3`, name: "edge", scopeNote: "", deprecated: true };
    renderWidget(<Harness vocabulary={SMALL} initial={[edge]} />, draft());
    const group = await screen.findByRole("list", { name: "Sides terms" });
    const pill = within(group).getByRole("button", { name: "edge deprecated" });
    expect(pill.getAttribute("aria-pressed")).toBe("true");
    await user.click(pill);
    expect(valuesOf()).toBe("");
    // Once removed, it is not offered again.
    expect(within(group).queryByRole("button", { name: /edge/ })).toBeNull();
  });

  it("shows a larger set as a searchable list", async () => {
    const user = userEvent.setup();
    const requests = stubFetch({});
    renderWidget(<Harness vocabulary={LARGE} />, draft());
    const input = await screen.findByRole("combobox", { name: "Search terms for Sides" });
    await user.type(input, "met");
    const listbox = screen.getByRole("listbox", { name: "Terms for Sides" });
    expect(
      within(listbox)
        .getAllByRole("option")
        .map((option) => option.textContent),
    ).toEqual(["metres"]);
    await user.keyboard("{ArrowDown}{Enter}");
    expect(valuesOf()).toBe(`${AAT}u6`);
    // Enumerated sets are filtered in the browser; only the equivalents of the value are asked for.
    const paths = new Set(requests.map((request) => new URL(request.url).pathname));
    expect([...paths]).toEqual(["/api/vocab/entity-labels"]);
  });
});

describe("ValueSetPicker, rule", () => {
  it("shows the pinned shortlist on focus and adds by keyboard", async () => {
    const user = userEvent.setup();
    stubFetch({
      "GET /api/vocab/vocab%3Agender/terms": () =>
        Response.json([
          {
            uri: FEMALE,
            label: "female",
            scope_note: "Of the female sex.",
            deprecated: false,
            pinned: true,
            usage_count: 3,
            source: "aat",
          },
          {
            uri: MALE,
            label: "male",
            scope_note: null,
            deprecated: true,
            pinned: true,
            usage_count: 2,
            source: "aat",
          },
        ]),
    });
    renderWidget(<Harness vocabulary={GENDER} />, draft());
    const input = await screen.findByRole("combobox", { name: "Search terms for Gender" });
    await user.tab();
    expect(document.activeElement).toBe(input);
    const listbox = screen.getByRole("listbox", { name: "Terms for Gender" });
    // Deprecated terms are never offered.
    expect(
      within(listbox)
        .getAllByRole("option")
        .map((option) => option.textContent),
    ).toEqual(["female"]);
    const option = within(listbox).getByRole("option", { name: "female" });
    expect(option.title).toBe("Of the female sex.");
    const note = option.getAttribute("aria-describedby") ?? "";
    expect(document.getElementById(note)?.textContent).toBe("Of the female sex.");
    await user.keyboard("{ArrowDown}");
    expect(input.getAttribute("aria-activedescendant")).toBe(option.id);
    await user.keyboard("{Enter}");
    expect(valuesOf()).toBe(FEMALE);
    // A chip for the value; the term is shown, but cannot be added again.
    expect(screen.getByRole("button", { name: "Remove female" })).toBeTruthy();
    const added = await within(listbox).findByRole("option", { name: "female (already added)" });
    expect(added.getAttribute("aria-disabled")).toBe("true");
    await user.keyboard("{ArrowDown}{Enter}");
    await user.click(added);
    expect(valuesOf()).toBe(FEMALE);
  });

  it("searches the server 150 ms after typing and closes with Escape", async () => {
    const user = userEvent.setup();
    const requests = stubFetch({
      "GET /api/vocab/vocab%3Agender/terms": (request) => {
        const q = new URL(request.url).searchParams.get("q");
        return Response.json(
          q === "non"
            ? [
                {
                  uri: NONBINARY,
                  label: "non-binary",
                  scope_note: null,
                  deprecated: false,
                  pinned: false,
                  usage_count: 1,
                  source: "aat",
                },
              ]
            : [],
        );
      },
    });
    renderWidget(<Harness vocabulary={GENDER} />, draft());
    const input = await screen.findByRole("combobox", { name: "Search terms for Gender" });
    await user.type(input, "non");
    const listbox = await screen.findByRole("listbox", { name: "Terms for Gender" });
    await within(listbox).findByRole("option", { name: "non-binary" });
    const asked = requests.map((request) => new URL(request.url).searchParams.get("q"));
    // Debounced: no request for "n" or "no".
    expect(asked).not.toContain("n");
    expect(asked).not.toContain("no");
    expect(asked).toContain("non");
    await user.keyboard("{Escape}");
    expect(input.getAttribute("aria-expanded")).toBe("false");
    await user.keyboard("{Escape}");
    expect((input as HTMLInputElement).value).toBe("");
    expect(valuesOf()).toBe("");
  });

  it("removes a focused chip with Delete; a deprecated value has a badge", async () => {
    const user = userEvent.setup();
    stubFetch({ "GET /api/vocab/vocab%3Agender/terms": () => Response.json([]) });
    const values = [
      { key: "a", id: FEMALE, name: "female", scopeNote: "Of the female sex.", deprecated: false },
      { key: "b", id: MALE, name: "male", scopeNote: "", deprecated: true },
    ];
    renderWidget(<Harness vocabulary={GENDER} initial={values} />, draft());
    const chips = await screen.findByRole("list", { name: "Gender values" });
    const male = within(chips).getByRole("button", { name: "Remove male (deprecated)" });
    expect(male.textContent).toContain("deprecated");
    const female = within(chips).getByRole("button", { name: "Remove female" });
    expect(female.title).toBe("Of the female sex.");
    female.focus();
    await user.keyboard("{ArrowRight}");
    expect(document.activeElement).toBe(male);
    await user.keyboard("{Delete}");
    expect(valuesOf()).toBe(FEMALE);
    await waitFor(() =>
      expect(document.activeElement).toBe(screen.getByRole("button", { name: "Remove female" })),
    );
  });
});

describe("ValueSetPicker, a concept the list has by another address (issue #359)", () => {
  const LOCAL = "https://data.test/id/01a2a4c4-0af4-7464-a5cb-fd3cf8aaf6e3";
  const local = (label: string): Reference => ({ id: LOCAL, type: "Type", label, metatypes: [] });
  const BACK_SIDE = [local("back side")];
  const METRES = [local("m")];
  const facts = (equivalents: string[]) => () =>
    Response.json([
      { uri: LOCAL, type: "Type", label: "", vocab_ids: [], metatype_uris: [], equivalents },
    ]);

  it("does not press the pill of a term the list has as a local record", async () => {
    const user = userEvent.setup();
    stubFetch({ "GET /api/vocab/entity-labels": facts([`${AAT}2`]) });
    renderWidget(<Harness vocabulary={SMALL} elsewhere={BACK_SIDE} />, draft());
    const pill = await screen.findByRole("button", {
      name: "verso already added as back side",
    });
    expect(pill.getAttribute("aria-disabled")).toBe("true");
    expect(pill.getAttribute("aria-pressed")).toBe("false");
    await user.click(pill);
    expect(valuesOf()).toBe("");
    await user.click(screen.getByRole("button", { name: "recto" }));
    expect(valuesOf()).toBe(`${AAT}1`);
  });

  it("does not add such a term from the search list", async () => {
    const user = userEvent.setup();
    stubFetch({ "GET /api/vocab/entity-labels": facts([`${AAT}u6`]) });
    renderWidget(<Harness vocabulary={LARGE} elsewhere={METRES} />, draft());
    await user.type(await screen.findByRole("combobox", { name: "Search terms for Sides" }), "met");
    const option = await screen.findByRole("option", { name: "metres (already added as m)" });
    await user.keyboard("{ArrowDown}{Enter}");
    await user.click(option);
    expect(valuesOf()).toBe("");
  });
});
