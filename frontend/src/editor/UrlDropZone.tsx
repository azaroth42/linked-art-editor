import { type DragEvent, useCallback, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { useIntrospect } from "../api/hooks/introspect.ts";
import { SECONDARY_BUTTON } from "../app/styles.ts";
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

/**
 * The record header's drop zone for links (Step 2.12, spec §6.4): drop an image, IIIF Manifest,
 * IIIF image service, web page or linked-data URL here and the server looks it up
 * (`POST /api/introspect`); `DropDisambiguation` then asks whether to add it as a representation,
 * as `subject_of` or, for linked data, as `equivalent`. "Add from a web address" does the same
 * from the keyboard or with a single pointer. Shown only while the draft can be edited.
 */
export function UrlDropZone() {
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

  if (drop === null || drop.disabled) {
    return null;
  }

  const lookUp = (value: string) => {
    setError(null);
    introspect.mutate(value.trim(), {
      onSuccess: setResult,
      onError: (failure) => setError(errorMessage(failure) ?? t("introspect.failed")),
    });
  };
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
    <section
      aria-labelledby={headingId}
      className="flex w-full flex-col gap-2 rounded border border-slate-300 p-3"
    >
      <h2 id={headingId} className="font-semibold text-slate-900">
        {t("introspect.heading")}
      </h2>
      <div
        data-testid="url-drop-zone"
        className={`rounded border-2 border-dashed px-3 py-4 text-center ${
          over ? "border-blue-700 bg-blue-50" : "border-slate-400"
        }`}
        onDragOver={onDragOver}
        onDragLeave={() => setOver(false)}
        onDrop={onDrop}
      >
        <p className="text-slate-800">{t("introspect.drop_here")}</p>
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
