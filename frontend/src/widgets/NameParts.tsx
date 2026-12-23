import { useId, useRef } from "react";
import { useTranslation } from "react-i18next";

import type { BundleVocabulary } from "../api/hooks/editing.ts";
import { addNode, removeEntry, setScalar, type YMap } from "../crdt/paths.ts";
import { useEntries, useValue, useWidgetEnv } from "./environment.ts";
import { ENTRY, FIELD, HELP, INPUT, LABEL, ROW, REMOVE_BUTTON, SMALL_BUTTON } from "./styles.ts";
import { TermSelect } from "./TermSelect.tsx";
import { useBoundText } from "./useBoundText.ts";
import { TYPE_FIELD } from "./vocab.ts";

/** The parts of a `Name`, relative to the name: each a `Name` of its own (`core.json`). */
export const NAME_PARTS_PATH = "part[Name]";

interface NamePartsProps {
  /** The `Name` map. */
  entry: YMap;
  /** The name's accessible name, e.g. "Names 1". */
  name: string;
  /** The Value Set of the parts' type (`vocab:person_name_parts`), if one is bound. */
  vocabulary: BundleVocabulary | null;
  /** That Value Set is its path's single binding and claims every value there (ADR-0048). */
  claimsAll: boolean;
}

/**
 * The parts of one name (issue #199, linked.art Names: "Name Parts"): each part's text and its
 * type (Given Name, Family Name, …). "Add name part" adds `{type: Name, content: ""}` to the
 * name's `part` in one write; removing a part removes only it. The name's own text is not
 * changed by its parts. Shown when the parts' type has a Value Set bound for the record class
 * (Person) or the name already has parts; every other property of a part is kept. On a path
 * whose single binding claims every value (ADR-0048) a type outside the Value Set (LUX's own
 * Given Name concept) is shown as the part's type, and a choice replaces it.
 */
export function NameParts({ entry, name, vocabulary, claimsAll }: NamePartsProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const parts = useEntries(env.doc, NAME_PARTS_PATH, entry);
  if (vocabulary === null && parts.length === 0) {
    return null;
  }
  const label = t("widgets.name_parts.label", { name });
  const add = () =>
    addNode(
      env.doc,
      NAME_PARTS_PATH,
      { content: "" },
      {
        base: entry,
        origin: env.origin,
      },
    );

  return (
    <div role="group" aria-label={label} className="flex flex-col gap-2 ps-4">
      <p className={LABEL}>{label}</p>
      {parts.length === 0 && <p className={HELP}>{t("widgets.name_parts.empty")}</p>}
      {parts.map(([key, part], index) => (
        <NamePart
          key={key}
          part={part}
          name={t("widgets.name_parts.part", { name, number: index + 1 })}
          vocabulary={vocabulary}
          claimsAll={claimsAll}
          onRemove={() =>
            removeEntry(env.doc, NAME_PARTS_PATH, key, { base: entry, origin: env.origin })
          }
        />
      ))}
      <div>
        <button type="button" className={SMALL_BUTTON} disabled={env.disabled} onClick={add}>
          {t("widgets.name_parts.add", { name })}
        </button>
      </div>
    </div>
  );
}

interface NamePartProps {
  part: YMap;
  /** The part's accessible name, e.g. "Part 1 of Names 1". */
  name: string;
  vocabulary: BundleVocabulary | null;
  claimsAll: boolean;
  onRemove: () => void;
}

/** One name part: its `content` (a `Y.Text`, spliced) and its type. */
function NamePart({ part, name, vocabulary, claimsAll, onRemove }: NamePartProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const id = useId();
  const content = useValue(env.doc, "content", part);
  const text = typeof content === "string" ? content : "";
  const field = useRef<HTMLInputElement>(null);
  useBoundText(field, text);

  return (
    <div className={`${ENTRY} ${ROW}`}>
      <div className={FIELD}>
        <label htmlFor={id} className={LABEL}>
          {name}
        </label>
        <input
          id={id}
          type="text"
          ref={field}
          className={INPUT}
          defaultValue={text}
          disabled={env.disabled}
          onChange={(event) =>
            setScalar(env.doc, "content", event.target.value, { base: part, origin: env.origin })
          }
        />
      </div>
      <TermSelect
        label={t("widgets.text.type", { name })}
        vocabulary={vocabulary}
        base={part}
        claim={claimsAll ? () => true : null}
        {...TYPE_FIELD}
      />
      <button type="button" className={REMOVE_BUTTON} disabled={env.disabled} onClick={onRemove}>
        {t("widgets.remove", { name })}
      </button>
    </div>
  );
}
