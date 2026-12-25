import { type DragEvent, useCallback, useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { useIntrospect } from "../api/hooks/introspect.ts";
import { PANEL_HEADING, SECONDARY_BUTTON, TOOL_AREA } from "../app/styles.ts";
import { useErrorMessage } from "../app/useErrorMessage.ts";
import { ERROR, FIELD, HELP, INPUT, LABEL, ROW } from "../widgets/styles.ts";
import { useEditorDrop } from "./dropContext.ts";
import { DropDisambiguation } from "./DropDisambiguation.tsx";
import {
  type IntrospectResult,
  type IntrospectTarget,
  isHttpUrl,
  mayCarryUrl,
  urlFromDataTransfer,
} from "./introspection.ts";

interface UrlDropZoneProps {
  /** The area's `id`, for the button that shows it. */
  id?: string;
  hidden?: boolean;
  /** An address dropped elsewhere; a new `nonce` looks it up (again). */
  incoming?: { url: string; nonce: number } | null;
}

/**
 * The record header's drop zone for links (Step 2.12, spec §6.4): drop an image, IIIF Manifest,
 * IIIF image service, web page or linked-data URL here and the server looks it up
 * (`POST /api/introspect`); `DropDisambiguation` then asks whether to add it as a representation,
 * as `subject_of` or, for linked data, as `equivalent`. "Add from a web address" does the same
 * from the keyboard or with a single pointer. Shown only while the draft can be edited.
 *
 * It is one of the record's tools (`RecordToolsBar`, issue #392): `hidden` keeps it rendered and
 * out of sight, and an address dropped on the bar arrives as `incoming` and is looked up as one
 * dropped here.
 */
export function UrlDropZone({ id, hidden = false, incoming = null }: UrlDropZoneProps) {
  const { t } = useTranslation("editor");
  const drop = useEditorDrop();
  const introspect = useIntrospect();
  const errorMessage = useErrorMessage();
  const headingId = useId();
  const inputId = useId();
  const helpId = useId();
  const errorId = useId();
  const input = useRef<HTMLInputElement>(null);
  const [url, setUrl] = useState("");
  const [over, setOver] = useState(false);
  const [result, setResult] = useState<IntrospectResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const close = useCallback(() => {
    setResult(null);
    input.current?.focus();
  }, []);

  const lookUp = (value: string) => {
    setError(null);
    introspect.mutate(value.trim(), {
      onSuccess: setResult,
      onError: (failure) => setError(errorMessage(failure) ?? t("introspect.failed")),
    });
  };
  // Each address handed in is looked up once: `handled` is the last one that was.
  const usable = drop !== null && !drop.disabled;
  const handled = useRef(0);
  const lookUpRef = useRef(lookUp);
  lookUpRef.current = lookUp;
  useEffect(() => {
    if (usable && incoming !== null && incoming.nonce !== handled.current) {
      handled.current = incoming.nonce;
      setUrl(incoming.url);
      lookUpRef.current(incoming.url);
    }
  }, [usable, incoming]);

  if (drop === null || drop.disabled) {
    return null;
  }

  const choose = (target: IntrospectTarget) => {
    if (result !== null) {
      drop.addUrl(result, target);
    }
    setUrl("");
    close();
  };
  const onDragOver = (event: DragEvent<HTMLElement>) => {
    if (mayCarryUrl(event.dataTransfer)) {
      event.preventDefault();
      event.dataTransfer.dropEffect = "copy";
      setOver(true);
    }
  };
  const onDrop = (event: DragEvent<HTMLElement>) => {
    setOver(false);
    const dropped = urlFromDataTransfer(event.dataTransfer);
    if (dropped !== null) {
      event.preventDefault();
      setUrl(dropped);
      lookUp(dropped);
    }
  };

  return (
    <section id={id} hidden={hidden} aria-labelledby={headingId} className={TOOL_AREA}>
      <h2 id={headingId} className={PANEL_HEADING}>
        {t("introspect.heading")}
      </h2>
      <div
        data-testid="url-drop-zone"
        className={`rounded-control border-2 border-dashed px-3 py-3 text-sm text-center ${
          over ? "border-accent bg-accent-tint" : "border-line-strong"
        }`}
        onDragOver={onDragOver}
        onDragLeave={() => setOver(false)}
        onDrop={onDrop}
      >
        <p className="text-ink">{t("introspect.drop_here")}</p>
      </div>
      <form
        className={ROW}
        onSubmit={(event) => {
          event.preventDefault();
          if (isHttpUrl(url)) {
            lookUp(url);
          }
        }}
      >
        <div className={`${FIELD} min-w-0 flex-1`}>
          <label htmlFor={inputId} className={LABEL}>
            {t("introspect.url_label")}
          </label>
          <input
            id={inputId}
            ref={input}
            type="url"
            inputMode="url"
            className={INPUT}
            value={url}
            aria-describedby={error === null ? helpId : `${helpId} ${errorId}`}
            aria-invalid={error === null ? undefined : true}
            onChange={(event) => setUrl(event.target.value)}
          />
          <p id={helpId} className={HELP}>
            {t("introspect.url_help")}
          </p>
        </div>
        <button
          type="submit"
          className={SECONDARY_BUTTON}
          disabled={introspect.isPending || !isHttpUrl(url)}
        >
          {introspect.isPending ? t("introspect.looking_up_short") : t("introspect.look_up")}
        </button>
      </form>
      {error !== null && (
        <p id={errorId} className={ERROR} data-testid="introspect-error">
          {error}
        </p>
      )}
      {result !== null && <DropDisambiguation result={result} onChoose={choose} onCancel={close} />}
    </section>
  );
}
