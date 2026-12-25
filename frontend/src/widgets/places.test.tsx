import { cleanup, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { BundleVocabulary } from "../api/hooks/editing.ts";
import { stubFetch } from "../api/testing.ts";
import { hydrate } from "../crdt/hydrate.ts";
import { listEntries } from "../crdt/paths.ts";
import { type EquivalentsOf, knownFrom, NOTHING_KNOWN } from "../vocab/concepts.ts";
import { routeClassification } from "../vocab/useVocabBundle.ts";
import { isOfKind, PROFESSIONAL_ACTIVITY_KIND } from "./activityKinds.ts";
import { claims } from "./classifications.ts";
import { DIMENSION_STATEMENT, isDimensionStatement } from "./dimensions.ts";
import { EDTF_TYPE } from "./edtfBounds.ts";
import { EdtfWidget } from "./EdtfWidget.tsx";
import {
  EXHIBITION,
  hasExhibitionType,
  hasTravellingType,
  isExhibition,
  TRAVELLING_EXHIBITION,
} from "./exhibition.ts";
import { LanguageSelect } from "./LanguageSelect.tsx";
import { hasProvenanceType, isProvenanceActivity, PROVENANCE_ACTIVITY } from "./provenance.ts";
import { isPublication } from "./publication.ts";
import {
  AAT,
  BUNDLE,
  draft,
  FRENCH,
  optionReady,
  projected,
  RECORD_URI,
  renderWidget,
  slot,
} from "./testing.tsx";
import { TermSelect } from "./TermSelect.tsx";
import {
  findTerm,
  findVocabulary,
  languageOf,
  readReference,
  type Reference,
  TYPE_FIELD,
} from "./vocab.ts";

// Contract 1.19c §3 and §7.3 (issue #368, 6 of 6): every place of the browser that recognises a
// concept by a well-known address also recognises a concept here that names it as `equivalent`.
// Each case has a local concept that names the address as written, and one that names it with
// `https:`. The places that do not resolve keep their tests elsewhere, unchanged.

const LOCAL = "https://data.test/id/01a2a5c4-0af4-7464-a5cb-fd3cf8aaf001";
const PROFESSIONAL = `${AAT}300393177`;
const PAINTING = `${AAT}300033618`;
const EXCLUDED = `${AAT}300133025`;
const MATERIALS_DESCRIPTION = `${AAT}300435429`;

const LANGUAGE = "Language";
const TYPE = "Type";
const https = (uri: string) => uri.replace("http:", "https:");
const spellings = [
  ["as written", (uri: string) => uri],
  ["with https", https],
] as const;
/** What the concept records here say: `LOCAL` stands for `address`. */
const localFor = (address: string): EquivalentsOf => knownFrom({ [LOCAL]: [address] });
const local = (more: object = {}) => ({ id: LOCAL, type: "Type", ...more });
const reference = (json: unknown) => readReference(json) as Reference;

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe.each(spellings)("a local concept that names the address %s", (_, written) => {
  it("is the language it stands for (places 15, 16)", () => {
    expect(languageOf(reference(local()), localFor(written(FRENCH)))).toBe("fr");
    expect(languageOf(reference(local()), NOTHING_KNOWN)).toBeNull();
    // Stated on the reference itself.
    const inline = local({ equivalent: [{ id: written(FRENCH), type: "Language" }] });
    expect(languageOf(reference(inline), NOTHING_KNOWN)).toBe("fr");
  });

  it("is the kind of activity it stands for (place 18)", () => {
    const known = localFor(written(PROFESSIONAL));
    const activity = { type: "Activity", classified_as: [local()] };
    expect(isOfKind(activity, PROFESSIONAL_ACTIVITY_KIND, known)).toBe(true);
    expect(isOfKind(activity, PROFESSIONAL_ACTIVITY_KIND, NOTHING_KNOWN)).toBe(false);
    const publishing = localFor(written(`${AAT}300054686`));
    expect(isPublication(activity, publishing)).toBe(true);
    expect(isPublication(activity, NOTHING_KNOWN)).toBe(false);
  });

  it("is a provenance activity (place 19)", () => {
    const known = localFor(written(PROVENANCE_ACTIVITY));
    expect(isProvenanceActivity({ type: "Activity", classified_as: [local()] }, known)).toBe(true);
    expect(hasProvenanceType([local()], known)).toBe(true);
    expect(hasProvenanceType([local()], NOTHING_KNOWN)).toBe(false);
  });

  it("is an exhibition (place 20)", () => {
    expect(hasExhibitionType([local()], localFor(written(EXHIBITION)))).toBe(true);
    const travelling = localFor(written(TRAVELLING_EXHIBITION));
    expect(hasTravellingType([local()], travelling)).toBe(true);
    expect(hasExhibitionType([local()], travelling)).toBe(true);
    expect(isExhibition({ type: "Activity", classified_as: [local()] }, travelling)).toBe(true);
    expect(hasExhibitionType([local()], NOTHING_KNOWN)).toBe(false);
  });

  it("is a dimension statement (place 21)", () => {
    const doc = hydrate({
      id: RECORD_URI,
      type: "HumanMadeObject",
      referred_to_by: [{ type: "LinguisticObject", content: "33 cm", classified_as: [local()] }],
    });
    const [entry] = listEntries(doc, "referred_to_by");
    if (entry === undefined) {
      throw new Error("no statement");
    }
    expect(isDimensionStatement(entry[1], localFor(written(DIMENSION_STATEMENT)))).toBe(true);
    expect(isDimensionStatement(entry[1], NOTHING_KNOWN)).toBe(false);
  });

  it("is claimed as the term it stands for, unless that is excluded (places 22, 24, 25)", () => {
    const works = findVocabulary(BUNDLE, "vocab:type_of_work");
    if (works === null) {
      throw new Error("no vocabulary");
    }
    expect(claims(works, reference(local()), localFor(written(PAINTING)))).toBe(true);
    expect(claims(works, reference(local()), NOTHING_KNOWN)).toBe(false);
    // An excluded term stays excluded under another address, also with the rule's metatype.
    const metatype = { classified_as: [{ id: `${AAT}300435443`, type: "Type" }] };
    expect(claims(works, reference(local(metatype)), localFor(written(EXCLUDED)))).toBe(false);
    expect(claims(works, reference(local(metatype)), NOTHING_KNOWN)).toBe(true);
  });

  it("goes to the card of the term it stands for (place 24)", () => {
    const facts = (equivalents: string[]) => ({ vocab_ids: [], metatype_uris: [], equivalents });
    const route = (equivalents: string[]) =>
      routeClassification(BUNDLE, "HumanMadeObject", LOCAL, facts(equivalents));
    expect(route([written(PAINTING)])).toBe("vocab:type_of_work");
    expect(route([written(`${AAT}300021140`)])).toBe("vocab:style");
    expect(route([])).toBeNull();
    // An excluded one is not claimed by the rule's metatype.
    const excluded = { vocab_ids: [], metatype_uris: [`${AAT}300435443`] };
    expect(
      routeClassification(BUNDLE, "HumanMadeObject", LOCAL, {
        ...excluded,
        equivalents: [written(EXCLUDED)],
      }),
    ).toBeNull();
    expect(routeClassification(BUNDLE, "HumanMadeObject", LOCAL, excluded)).toBe(
      "vocab:type_of_work",
    );
  });

  it("is labelled as the term it stands for (place 26)", () => {
    expect(findTerm(BUNDLE, { id: LOCAL }, localFor(written(PAINTING)))?.uri).toBe(PAINTING);
    expect(findTerm(BUNDLE, { id: LOCAL }, NOTHING_KNOWN)).toBeNull();
    // Its own address comes first.
    expect(findTerm(BUNDLE, { id: PAINTING }, localFor(written(`${AAT}300041273`)))?.uri).toBe(
      PAINTING,
    );
  });

  it("is shown as French by the language select, and choosing French writes nothing (place 15)", async () => {
    const user = userEvent.setup();
    stubFetch({});
    const doc = hydrate({
      id: RECORD_URI,
      type: "LinguisticObject",
      language: [{ id: LOCAL, type: "Language" }],
    });
    const before = projected(doc);
    renderWidget(<LanguageSelect label={LANGUAGE} base={null} />, doc, {
      known: localFor(written(FRENCH)),
    });
    const select = await screen.findByLabelText<HTMLSelectElement>("Language");
    expect(select.value).toBe("fr");
    expect(select.selectedOptions[0]?.textContent).toBe("French");
    await user.selectOptions(select, "French");
    expect(projected(doc)).toEqual(before);
    await optionReady(select, "English");
    await user.selectOptions(select, "English");
    expect(projected(doc).language).toEqual([{ id: `${AAT}300388277`, type: "Language" }]);
  });

  it("names a date span as EDTF (place 23)", async () => {
    stubFetch({});
    const doc = draft({
      produced_by: {
        type: "Production",
        timespan: {
          type: "TimeSpan",
          identified_by: [{ type: "Name", content: "1642", classified_as: [local()] }],
        },
      },
    });
    const date = slot({
      id: "production_date",
      label: { en: "Production Date" },
      path: "produced_by.timespan",
      widget: "edtf",
      multiple: false,
    });
    renderWidget(<EdtfWidget slot={date} base={null} />, doc, {
      known: localFor(written(EDTF_TYPE)),
    });
    expect(await screen.findByLabelText("Production Date")).toHaveProperty("value", "1642");
  });
});

describe("a statement typed with a local Materials description (place 25)", () => {
  const STATEMENT_TYPES: BundleVocabulary = {
    id: "vocab:statement_types",
    version: 1,
    label: { en: "Statement types" },
    mode: "enumerated",
    enforcement: "extensible",
    terms: [
      {
        uri: MATERIALS_DESCRIPTION,
        label: { en: "Materials description" },
        default_label: "Materials description",
        is_default: false,
        deprecated: false,
      },
    ],
  };

  it.each(spellings)(
    "shows that type, not Not set, and choosing it writes nothing (%s)",
    async (_, written) => {
      const user = userEvent.setup();
      // Not one of the recognised concepts: the server says what the local one stands for.
      stubFetch({
        "GET /api/vocab/entity-labels": (request) =>
          Response.json(
            new URL(request.url).searchParams
              .getAll("uri")
              .filter((uri) => uri === LOCAL)
              .map((uri) => ({
                uri,
                type: "Type",
                label: "materials",
                vocab_ids: [],
                metatype_uris: [],
                equivalents: [written(MATERIALS_DESCRIPTION)],
              })),
          ),
      });
      const doc = hydrate({
        id: RECORD_URI,
        type: "LinguisticObject",
        content: "oil on canvas",
        classified_as: [local()],
      });
      const before = projected(doc);
      renderWidget(
        <TermSelect
          label={TYPE}
          vocabulary={STATEMENT_TYPES}
          base={null}
          property={TYPE_FIELD.property}
          referenceType={TYPE_FIELD.referenceType}
          singleValued
        />,
        doc,
      );
      const select = await screen.findByLabelText<HTMLSelectElement>("Type");
      await waitFor(() => expect(select.value).toBe(MATERIALS_DESCRIPTION));
      expect(select.selectedOptions[0]?.textContent).toBe("Materials description");
      await user.selectOptions(select, "Materials description");
      expect(projected(doc)).toEqual(before);
    },
  );
});
