import { useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import * as Y from "yjs";

import { getPath, removeValue, setScalar, valueToJson, type YMap } from "../crdt/paths.ts";
import { useValue, useWidgetEnv } from "./environment.ts";
import { CURRENCIES } from "./provenance.ts";
import { ERROR, FIELD, INPUT, LABEL, ROW } from "./styles.ts";
import { TermSelect } from "./TermSelect.tsx";
import { findVocabulary } from "./vocab.ts";

/** The path of a payment's amount (one `MonetaryAmount`, single-valued) from the payment. */
const AMOUNT = "paid_amount";

/** The keys an amount keeps when it holds nothing a cataloguer entered. */
const SYSTEM_KEYS: ReadonlySet<string> = new Set(["id", "type"]);

/** The class of a currency reference. */
const CURRENCY = "Currency";

interface MonetaryAmountFieldProps {
  /** The `Payment` node. */
  payment: YMap;
  /** The payment's accessible name, e.g. "Payment 1". */
  name: string;
}

/**
 * A payment's amount (issue #209; linked.art Acquisition page, "Payments"): `paid_amount` is
 * one `MonetaryAmount` with a numeric `value` and a `currency`. The value is written once it
 * reads as a finite number (typing "1." keeps the stored value until it does); the currency is a
 * select of `vocab:currencies` (named here, not bound), and a currency outside it is shown and
 * kept. The first write creates the amount (R21); clearing the value or the currency removes an
 * amount left with nothing but its type, in the same undo step. Other properties of the amount
 * (`_label`, a currency's `notation`) are kept.
 */
export function MonetaryAmountField({ payment, name }: MonetaryAmountFieldProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const valueId = useId();
  const errorId = useId();
  const stored = useValue(env.doc, `${AMOUNT}.value`, payment);
  const storedText = typeof stored === "number" ? String(stored) : "";
  const [text, setText] = useState(storedText);
  // Follow changes made elsewhere (another editor, undo) unless the field already says the same.
  useEffect(() => {
    setText((current) => (Number(current) === stored && current !== "" ? current : storedText));
  }, [stored, storedText]);
  const invalid = text.trim() !== "" && !Number.isFinite(Number(text));
  const options = { base: payment, origin: env.origin };

  /** Remove the amount if it holds nothing but its type (inside the caller's transaction). */
  const removeIfEmpty = () => {
    const [amount] = getPath(env.doc, AMOUNT, { base: payment });
    if (!(amount instanceof Y.Map)) {
      return;
    }
    const json = valueToJson(amount) as Record<string, unknown>;
    if (Object.keys(json).every((key) => SYSTEM_KEYS.has(key))) {
      removeValue(env.doc, AMOUNT, options);
    }
  };

  const onChange = (next: string) => {
    setText(next);
    const number = Number(next);
    if (next.trim() === "") {
      env.doc.transact(() => {
        removeValue(env.doc, `${AMOUNT}.value`, options);
        removeIfEmpty();
      }, env.origin);
    } else if (Number.isFinite(number)) {
      setScalar(env.doc, `${AMOUNT}.value`, number, options);
    }
  };

  return (
    <div className={ROW}>
      <div className={FIELD}>
        <label htmlFor={valueId} className={LABEL}>
          {t("widgets.provenance.amount", { name })}
        </label>
        <input
          id={valueId}
          type="text"
          inputMode="decimal"
          className={INPUT}
          value={text}
          disabled={env.disabled}
          aria-invalid={invalid}
          aria-describedby={invalid ? errorId : undefined}
          onChange={(event) => onChange(event.target.value)}
        />
        {invalid && (
          <p id={errorId} className={ERROR}>
            {t("widgets.dimension.not_a_number")}
          </p>
        )}
      </div>
      <TermSelect
        label={t("widgets.provenance.currency", { name })}
        vocabulary={findVocabulary(env.bundle, CURRENCIES)}
        base={payment}
        property={`${AMOUNT}.currency`}
        referenceType={CURRENCY}
        singleValued
        afterChange={removeIfEmpty}
      />
    </div>
  );
}
