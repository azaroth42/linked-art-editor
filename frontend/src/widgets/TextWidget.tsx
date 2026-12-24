import { useId, useRef } from "react";
import { useTranslation } from "react-i18next";

import { parsePath } from "../crdt/pathSyntax.ts";
import { removeValue, setScalar } from "../crdt/paths.ts";
import { useSlotText, useValue, useWidgetEnv, type WidgetProps } from "./environment.ts";
import { FIELD, HELP, INPUT, SLOT_LABEL, TEXTAREA } from "./styles.ts";
import { useBoundText } from "./useBoundText.ts";
import { useSmartPaste } from "./useSmartPaste.tsx";

/**
 * `text`: the one string literal the slot path addresses, a last-writer-wins value. Clearing the
 * field removes the property. Pasting a URL or WKT into it offers Smart Paste (Step 2.12).
 *
 * A path that ends in `content` (a text's own content, issue #204) is a `Y.Text` (R8.2): it is
 * edited in a text area, each change the one splice that turns the old text into the new, and a
 * change made elsewhere does not move the caret ({@link useBoundText}).
 */
export function TextWidget({ slot, base }: WidgetProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const id = useId();
  const helpId = useId();
  const { label, help } = useSlotText(slot);
  const value = useValue(env.doc, slot.path, base);
  const smartPaste = useSmartPaste();
  const text = typeof value === "string" ? value : "";
  const area = useRef<HTMLTextAreaElement>(null);
  useBoundText(area, text);
  const multiline = parsePath(slot.path).at(-1)?.key === "content";

  const onChange = (next: string) => {
    if (next === "") {
      removeValue(env.doc, slot.path, { base, origin: env.origin });
    } else {
      setScalar(env.doc, slot.path, next, { base, origin: env.origin });
    }
  };

  return (
    <div className={FIELD}>
      <label htmlFor={id} className={SLOT_LABEL}>
        {slot.required ? t("widgets.required_label", { label }) : label}
      </label>
      {multiline ? (
        <textarea
          id={id}
          ref={area}
          className={TEXTAREA}
          rows={6}
          defaultValue={text}
          disabled={env.disabled}
          aria-describedby={help === "" ? undefined : helpId}
          onChange={(event) => onChange(event.target.value)}
        />
      ) : (
        <input
          id={id}
          type="text"
          className={INPUT}
          value={text}
          disabled={env.disabled}
          aria-describedby={help === "" ? undefined : helpId}
          onChange={(event) => onChange(event.target.value)}
          onPaste={smartPaste.onPaste}
        />
      )}
      {help !== "" && (
        <p id={helpId} className={HELP}>
          {help}
        </p>
      )}
      {smartPaste.offer}
    </div>
  );
}
