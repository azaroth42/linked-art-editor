import { useId, useRef } from "react";

import { removeEntry, setScalar, type YMap } from "../crdt/paths.ts";
import { useYPath } from "../crdt/useYPath.ts";
import { useEntries, useWidgetEnv } from "./environment.ts";
import { FIELD, INPUT, LABEL } from "./styles.ts";
import { useBoundText } from "./useBoundText.ts";

interface NameFieldProps {
  /** The field's label, e.g. "Title of Images 1". */
  label: string;
  /** The node the names belong to, or the node `namesPath` reaches it through. */
  base: YMap | null;
  /** The path of the names from `base`, ending in `identified_by[Name]`. */
  namesPath: string;
}

/**
 * The first `Name` of an embedded node (a digital object's title, a right's display name) as
 * one text field. The first character typed creates the name (and the nodes the path reaches
 * through); clearing the field removes the name, since an empty name would not pass validation
 * (LAE-RULE-003). Further names and every other property of a name are kept.
 */
export function NameField({ label, base, namesPath }: NameFieldProps) {
  const env = useWidgetEnv();
  const id = useId();
  const names = useEntries(env.doc, namesPath, base);
  const { json: contents } = useYPath(env.doc, `${namesPath}.content`, { base });
  const text = typeof contents[0] === "string" ? contents[0] : "";
  const field = useRef<HTMLInputElement>(null);
  useBoundText(field, text);

  const write = (next: string) => {
    const first = names[0];
    if (first === undefined) {
      if (next !== "") {
        setScalar(env.doc, `${namesPath}.content`, next, { base, origin: env.origin });
      }
    } else if (next === "") {
      removeEntry(env.doc, namesPath, first[0], { base, origin: env.origin });
    } else {
      setScalar(env.doc, "content", next, { base: first[1], origin: env.origin });
    }
  };

  return (
    <div className={FIELD}>
      <label htmlFor={id} className={LABEL}>
        {label}
      </label>
      <input
        id={id}
        type="text"
        ref={field}
        className={INPUT}
        defaultValue={text}
        disabled={env.disabled}
        onChange={(event) => write(event.target.value)}
      />
    </div>
  );
}
