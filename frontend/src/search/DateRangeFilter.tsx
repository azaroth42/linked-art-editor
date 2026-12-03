import { type FormEvent, useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { FIELD, INPUT, LABEL, SMALL_BUTTON } from "../widgets/styles.ts";

interface DateRangeFilterProps {
  /** The years in the URL (`facet.date_from`, `facet.date_to`), `""` for none. */
  from: string;
  to: string;
  onApply: (from: string, to: string) => void;
}

/**
 * The date range filter: two years (negative for BCE), applied together. A record is kept when
 * its dates overlap the range (`lae.search.facets`); either year may be left blank.
 */
export function DateRangeFilter({ from, to, onApply }: DateRangeFilterProps) {
  const { t } = useTranslation("search");
  const fromId = useId();
  const toId = useId();
  const [start, setStart] = useState(from);
  const [end, setEnd] = useState(to);

  function submit(event: FormEvent) {
    event.preventDefault();
    onApply(start, end);
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-2">
      <fieldset className="flex flex-col gap-2">
        <legend className="mb-1 font-semibold text-slate-900">{t("dates.legend")}</legend>
        <div className="flex gap-2">
          <div className={FIELD}>
            <label htmlFor={fromId} className={LABEL}>
              {t("dates.from")}
            </label>
            <input
              id={fromId}
              type="number"
              inputMode="numeric"
              min={-9999}
              max={9999}
              step={1}
              className={`${INPUT} w-24`}
              value={start}
              onChange={(event) => setStart(event.target.value)}
            />
          </div>
          <div className={FIELD}>
            <label htmlFor={toId} className={LABEL}>
              {t("dates.to")}
            </label>
            <input
              id={toId}
              type="number"
              inputMode="numeric"
              min={-9999}
              max={9999}
              step={1}
              className={`${INPUT} w-24`}
              value={end}
              onChange={(event) => setEnd(event.target.value)}
            />
          </div>
        </div>
      </fieldset>
      <button type="submit" className={`${SMALL_BUTTON} self-start`}>
        {t("dates.apply")}
      </button>
    </form>
  );
}
