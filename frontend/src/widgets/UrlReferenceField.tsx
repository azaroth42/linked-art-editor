import { type KeyboardEvent, useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { addReference, type YMap } from "../crdt/paths.ts";
import { useYPath } from "../crdt/useYPath.ts";
import { referencesAt, removeReference } from "./edits.ts";
import { useWidgetEnv } from "./environment.ts";
import { ERROR, FIELD, HELP, INPUT, LABEL } from "./styles.ts";
import { httpUrl } from "./urls.ts";
import { readReference } from "./vocab.ts";

interface UrlReferenceFieldProps {
  label: string;
  help?: string;
  /** The node whose `property` is edited (with `property` relative to it). */
  base: YMap | null;
  /** A list of references, e.g. `access_point`; only its first one is edited. */
  property: string;
  /** The `type` of the reference written, e.g. `DigitalObject`. */
  referenceType: string;
  /** Take the focus when first shown (a newly added entry). */
  focusOnMount?: boolean;
}

/**
 * A web address stored as a reference `{id: <url>, type}`: the first reference of `property`
 * (`access_point`, `conforms_to` of a digital object). What is typed is written when the field
 * loses the focus or on Enter, in one undo step that replaces that first reference in place;
 * an address that is not an absolute `http(s)` URL is not written and an error says so. An empty
 * field removes the reference. Further references of the property stay as they are.
 */
export function UrlReferenceField({
  label,
  help = "",
  base,
  property,
  referenceType,
  focusOnMount = false,
}: UrlReferenceFieldProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const id = useId();
  const helpId = useId();
  const errorId = useId();
  const input = useRef<HTMLInputElement>(null);
  const { json } = useYPath(env.doc, property, { base });
  const current = json.map((value) => readReference(value)?.id).find((uri) => uri !== undefined);
  const [draft, setDraft] = useState<string | null>(null);
  const [invalid, setInvalid] = useState(false);

  useEffect(() => {
    if (focusOnMount) {
      input.current?.focus();
    }
  }, [focusOnMount]);

  const write = (uri: string | null) => {
    env.doc.transact(() => {
      const [first, second] = referencesAt(env.doc, property, base);
      if (first !== undefined) {
        removeReference(env.doc, property, first.key, { base, origin: env.origin });
      }
      if (uri !== null) {
        addReference(env.doc, property, uri, {
          base,
          origin: env.origin,
          type: referenceType,
          beforeKey: second?.key ?? null,
        });
      }
    }, env.origin);
  };

  const commit = () => {
    if (draft === null) {
      return;
    }
    const typed = draft.trim();
    if (typed !== (current ?? "")) {
      const uri = typed === "" ? null : httpUrl(typed);
      if (typed !== "" && uri === null) {
        setInvalid(true);
        return;
      }
      write(uri);
    }
    setDraft(null);
    setInvalid(false);
  };

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "Enter") {
      event.preventDefault();
      commit();
    }
  };

  const described = [help === "" ? null : helpId, invalid ? errorId : null].filter(Boolean);
  return (
    <div className={FIELD}>
      <label htmlFor={id} className={LABEL}>
        {label}
      </label>
      <input
        id={id}
        ref={input}
        type="url"
        inputMode="url"
        autoComplete="off"
        className={INPUT}
        value={draft ?? current ?? ""}
        disabled={env.disabled}
        aria-invalid={invalid}
        aria-describedby={described.length === 0 ? undefined : described.join(" ")}
        onChange={(event) => {
          setDraft(event.target.value);
          setInvalid(false);
        }}
        onBlur={commit}
        onKeyDown={onKeyDown}
      />
      {help !== "" && (
        <p id={helpId} className={HELP}>
          {help}
        </p>
      )}
      {invalid && (
        <p id={errorId} className={ERROR}>
          {t("widgets.digital_object.invalid_url")}
        </p>
      )}
    </div>
  );
}
