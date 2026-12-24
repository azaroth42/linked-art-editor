import { type KeyboardEvent, useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import type { YMap } from "../crdt/paths.ts";
import { useYPath } from "../crdt/useYPath.ts";
import { isFirstReference, replaceFirstReference } from "./edits.ts";
import { useWidgetEnv } from "./environment.ts";
import { OtherReferences } from "./OtherReferences.tsx";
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
  /** List the property's further references below; `false` when the caller does. */
  listOthers?: boolean;
  /** Take the focus when first shown (a newly added entry). */
  focusOnMount?: boolean;
  /** Turns the typed address into the one written (e.g. without `/info.json`). */
  normalize?: (uri: string) => string;
  /** Called inside the transaction of a write, with what was written (`null`: removed). */
  afterWrite?: ((uri: string | null) => void) | null;
  /** Called after a new address was written (e.g. to look it up). */
  onWritten?: ((uri: string) => void) | null;
}

/**
 * A web address stored as a reference `{id: <url>, type}`: the first reference of `property`
 * (`access_point`, `conforms_to` of a digital object). What is typed is written when the field
 * loses the focus or on Enter, in one undo step that replaces that first reference in place;
 * an address that is not an absolute `http(s)` URL is not written and an error says so. An empty
 * field removes the reference. Further references of the property stay as they are, listed below
 * ({@link OtherReferences}). `afterWrite` adds to the same transaction (one undo step); `onWritten` follows it.
 */
export function UrlReferenceField({
  label,
  help = "",
  base,
  property,
  referenceType,
  listOthers = true,
  focusOnMount = false,
  normalize = (uri: string) => uri,
  afterWrite = null,
  onWritten = null,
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
      replaceFirstReference(env.doc, property, uri, {
        base,
        origin: env.origin,
        type: referenceType,
      });
      afterWrite?.(uri);
    }, env.origin);
  };

  const commit = () => {
    if (draft === null) {
      return;
    }
    const typed = draft.trim();
    if (typed !== (current ?? "")) {
      const valid = typed === "" ? null : httpUrl(typed);
      if (typed !== "" && valid === null) {
        setInvalid(true);
        return;
      }
      const uri = valid === null ? null : normalize(valid);
      if (uri !== (current ?? null)) {
        write(uri);
        if (uri !== null) {
          onWritten?.(uri);
        }
      }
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
      {listOthers && (
        <OtherReferences label={label} property={property} base={base} exclude={isFirstReference} />
      )}
    </div>
  );
}
