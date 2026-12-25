import { createContext, useCallback, useContext, useId } from "react";
import { useTranslation } from "react-i18next";

import type { ProfileSlot } from "../../api/hooks/editing.ts";
import type { Diagnostic } from "../../api/hooks/publishing.ts";
import { useFormatters } from "../../i18n/useFormatters.ts";
import { SMALL_BUTTON } from "../../widgets/styles.ts";
import { useLanguage } from "../../widgets/environment.ts";
import { localized } from "../../widgets/vocab.ts";
import { isMissingRootLabel, messageParams, TERM_NOT_OFFERED } from "./messages.ts";

/** A diagnostic with the slot it is about (`locate.ts`), ready to list. */
export interface LocatedDiagnostic {
  diagnostic: Diagnostic;
  slot: ProfileSlot | null;
  /** Another record of a publish bundle (a new record this one refers to); absent: this one. */
  recordId?: string | null;
  /** The name the checked draft gives what the diagnostic points at (`nameAt`), if it has one. */
  name?: string | null;
}

/**
 * The names of the records and terms the record refers to, by address: what the server sent with
 * the record when it was loaded (`collectReferenceLabels`). The editor provides it, so that a
 * finding can name a term instead of printing its address; without it nothing is named.
 */
export const ReferenceNamesContext = createContext<ReadonlyMap<string, string>>(new Map());

/** A stable key for a diagnostic: what publish matches accepted warnings by, and the params. */
export function diagnosticKey(diagnostic: Diagnostic, recordId: string | null = null): string {
  return JSON.stringify([
    recordId,
    diagnostic.code,
    diagnostic.path,
    diagnostic.severity,
    diagnostic.params,
  ]);
}

/**
 * The localized message of a diagnostic: the `errors` entry of its code with its params (ICU).
 * A code without an entry falls back to the server's `message_en`, then to the code. A missing
 * root `_label` asks for a name instead: the label is derived from it (Step 1.19a).
 *
 * A term the field's list does not have (`LAE-VOCAB-002`) is said in the user's words, with the
 * term's name (`name`, else the name loaded with the record) instead of its address, the list's
 * identifier and the property path (issue #383); {@link useTechnicalMessage} keeps those.
 */
export function useDiagnosticMessage(): (diagnostic: Diagnostic, name?: string | null) => string {
  const { t } = useTranslation(["errors", "editor"]);
  const technical = useTechnicalMessage();
  const names = useContext(ReferenceNamesContext);
  return useCallback(
    (diagnostic: Diagnostic, name: string | null = null) => {
      if (isMissingRootLabel(diagnostic)) {
        return t("editor:validation.missing_label");
      }
      if (diagnostic.code === TERM_NOT_OFFERED) {
        const uri = diagnostic.params.uri;
        const term = name ?? (typeof uri === "string" ? (names.get(uri) ?? null) : null);
        return term === null
          ? t("editor:validation.term_not_offered_unnamed")
          : t("editor:validation.term_not_offered", { term });
      }
      return technical(diagnostic);
    },
    [t, technical, names],
  );
}

/** The message of a diagnostic as its code words it: addresses, identifiers and paths included. */
export function useTechnicalMessage(): (diagnostic: Diagnostic) => string {
  const { t, i18n } = useTranslation(["errors", "editor"]);
  const { locale } = useFormatters();
  return useCallback(
    (diagnostic: Diagnostic) =>
      i18n.exists(`errors:${diagnostic.code}`)
        ? t(`errors:${diagnostic.code}`, messageParams(diagnostic.params, locale))
        : diagnostic.message_en || diagnostic.code,
    [t, i18n, locale],
  );
}

const SEVERITY_STYLE: Record<Diagnostic["severity"], string> = {
  violation: "border-danger-line bg-danger-tint",
  warning: "border-warning-line bg-warning-tint",
  info: "border-line-strong bg-sunken",
};

interface DiagnosticListProps {
  items: readonly LocatedDiagnostic[];
  /** Scroll to and focus a slot; no "Go to" buttons without it. */
  onJump?: ((slotId: string) => void) | null;
}

/**
 * Diagnostics, one list item each: severity, localized message, and a button that moves to the
 * field it is about (or the pointer, when no field edits that place).
 */
export function DiagnosticList({ items, onJump = null }: DiagnosticListProps) {
  return (
    <ul className="flex flex-col gap-2">
      {items.map((item) => (
        <DiagnosticItem
          key={diagnosticKey(item.diagnostic, item.recordId ?? null)}
          item={item}
          onJump={onJump}
        />
      ))}
    </ul>
  );
}

function DiagnosticItem({
  item: { diagnostic, slot, recordId = null, name = null },
  onJump,
}: {
  item: LocatedDiagnostic;
  onJump: ((slotId: string) => void) | null;
}) {
  const { t } = useTranslation("editor");
  const message = useDiagnosticMessage();
  const technical = useTechnicalMessage();
  const language = useLanguage();
  // What the plain sentence leaves out stays one click away, for whoever maintains the lists.
  const details = diagnostic.code === TERM_NOT_OFFERED;
  const messageId = useId();
  return (
    <li
      className={`flex flex-col gap-1 rounded-control border border-s-4 px-3 py-2 ${SEVERITY_STYLE[diagnostic.severity]}`}
      data-severity={diagnostic.severity}
      data-code={diagnostic.code}
    >
      <span id={messageId} className="text-ink">
        {t("validation.item", {
          severity: t(`validation.severity.${diagnostic.severity}`),
          message: message(diagnostic, name),
        })}
      </span>
      {recordId !== null && (
        <span className="text-sm text-ink-muted">
          {t("validation.other_record", { id: recordId })}
        </span>
      )}
      {slot !== null && onJump !== null ? (
        <div>
          <button
            type="button"
            className={SMALL_BUTTON}
            aria-describedby={messageId}
            onClick={() => onJump(slot.id)}
          >
            {t("validation.go_to", { field: localized(slot.label, language) })}
          </button>
        </div>
      ) : (
        <span className="text-sm text-ink-muted">
          {diagnostic.path === ""
            ? t("validation.whole_record")
            : details
              ? t("validation.no_field")
              : t("validation.location", { path: diagnostic.path })}
        </span>
      )}
      {details && (
        <details className="text-sm text-ink-muted">
          <summary className="w-fit cursor-pointer py-0.5">{t("validation.details")}</summary>
          <p className="break-words" dir="ltr">
            {technical(diagnostic)}
          </p>
          <p className="break-words">{t("validation.location", { path: diagnostic.path })}</p>
        </details>
      )}
    </li>
  );
}
