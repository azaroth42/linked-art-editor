import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { normalizeWkt } from "./wkt.ts";
import { ERROR, FIELD, HELP, INPUT, LABEL, SMALL_BUTTON } from "./styles.ts";
import { useGazetteerAvailable, useGazetteerSearch } from "./useGazetteer.ts";

/**
 * "Seed from gazetteer" (Phase 2 Steps 2.12 and 2.14): search the TGN and GeoNames sidecars by
 * place name and copy the chosen place's geometry into the slot. Offered only when the server
 * has a gazetteer loaded. The results are buttons in a list, so the keyboard path is Tab and
 * Enter; a geometry that does not normalize is not written.
 */
export function GazetteerSeed({
  disabled,
  onSeed,
}: {
  disabled: boolean;
  onSeed: (wkt: string) => void;
}) {
  const { t } = useTranslation("editor");
  const available = useGazetteerAvailable();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [failed, setFailed] = useState(false);
  const search = useGazetteerSearch(open ? query : "");
  const inputId = useId();
  const panelId = useId();

  if (!available) {
    return null;
  }
  const results = search.data?.results ?? [];
  return (
    <>
      <button
        type="button"
        className={SMALL_BUTTON}
        disabled={disabled}
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((shown) => !shown)}
      >
        {t("wkt.seed_gazetteer")}
      </button>
      {open && (
        <div id={panelId} className="flex w-full flex-col gap-2" data-testid="gazetteer-panel">
          <div className={FIELD}>
            <label htmlFor={inputId} className={LABEL}>
              {t("wkt.gazetteer.search")}
            </label>
            <input
              id={inputId}
              className={INPUT}
              value={query}
              onChange={(event) => {
                setQuery(event.target.value);
                setFailed(false);
              }}
            />
          </div>
          {search.isError && <p className={ERROR}>{t("wkt.gazetteer.failed")}</p>}
          {failed && <p className={ERROR}>{t("wkt.gazetteer.unreadable")}</p>}
          {search.isSuccess && results.length === 0 && (
            <p className={HELP}>{t("wkt.gazetteer.none")}</p>
          )}
          {results.length > 0 && (
            <ul className="flex flex-col gap-1" aria-label={t("wkt.gazetteer.results")}>
              {results.map((result) => (
                <li key={result.id}>
                  <button
                    type="button"
                    className={SMALL_BUTTON}
                    disabled={disabled}
                    onClick={() => {
                      const normalized = normalizeWkt(result.wkt);
                      if (!normalized.ok) {
                        setFailed(true);
                        return;
                      }
                      onSeed(normalized.wkt);
                      setOpen(false);
                      setQuery("");
                    }}
                  >
                    {t("wkt.gazetteer.result", {
                      label: result.label,
                      context: result.context ?? t("wkt.gazetteer.no_context"),
                      source: t(`wkt.gazetteer.source.${result.source}`, {
                        defaultValue: result.source,
                      }),
                    })}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </>
  );
}
