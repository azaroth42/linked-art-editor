import { useState } from "react";
import { useTranslation } from "react-i18next";

import { PAGE_HEADING, SECONDARY_BUTTON, TABLE_CARD } from "../app/styles.ts";
import { useDocumentTitle } from "../app/useDocumentTitle.ts";
import { useFormatters } from "../i18n/useFormatters.ts";
import { ERROR, HELP } from "../widgets/styles.ts";
import { SidecarLoadForm } from "./SidecarLoadForm.tsx";
import { SidecarUnload } from "./SidecarUnload.tsx";
import { type SidecarDataset, useSidecars } from "./useSidecars.ts";

const LOADED_AT: Intl.DateTimeFormatOptions = { dateStyle: "medium", timeStyle: "short" };

/** The failure recorded by the last load that did not finish, if any. */
function lastFailure(dataset: SidecarDataset): { code: string; version: string } | null {
  const failure: unknown = dataset.manifest.last_failure;
  if (typeof failure !== "object" || failure === null) {
    return null;
  }
  const { code, version } = failure as { code?: unknown; version?: unknown };
  return typeof code === "string" && typeof version === "string" ? { code, version } : null;
}

/**
 * `/admin/sidecars`: the Sidecar Dataset Manager (Phase 2 Step 2.14), for users with
 * `manage_system`. One row per authority dataset (AAT, ULAN, TGN, the Wikidata subset,
 * GeoNames) with the live version, its entity count, when it was loaded and its status; "Load a
 * version" uploads a JSONL file (or names one already on the server) and "Unload" removes the
 * dataset. A version loaded without QLever says that it waits for the next index rebuild
 * (`in_index`). A load runs on the server after it is accepted; the table refreshes until it ends.
 */
export function SidecarsPage() {
  const { t } = useTranslation("admin");
  useDocumentTitle(t("sidecars.title"));
  const { formatDate, formatNumber } = useFormatters();
  const sidecars = useSidecars();
  const [loading, setLoading] = useState<string | null>(null);

  return (
    <div className="flex flex-col gap-4">
      <h1 className={PAGE_HEADING}>{t("sidecars.title")}</h1>
      <p className="max-w-prose text-ink-muted">{t("sidecars.intro")}</p>
      {sidecars.isError && <p className={ERROR}>{t("sidecars.list_failed")}</p>}
      {sidecars.isPending && <p className={HELP}>{t("sidecars.list_loading")}</p>}
      {sidecars.data !== undefined && (
        <table className={TABLE_CARD} data-testid="sidecar-table">
          <caption className="sr-only">{t("sidecars.caption")}</caption>
          <thead>
            <tr>
              <th scope="col">{t("sidecars.column.dataset")}</th>
              <th scope="col">{t("sidecars.column.version")}</th>
              <th scope="col">{t("sidecars.column.count")}</th>
              <th scope="col">{t("sidecars.column.loaded_at")}</th>
              <th scope="col">{t("sidecars.column.status")}</th>
              <th scope="col">{t("sidecars.column.actions")}</th>
            </tr>
          </thead>
          <tbody>
            {sidecars.data.map((dataset) => {
              const failure = lastFailure(dataset);
              return (
                <tr key={dataset.id} data-testid={`sidecar-${dataset.id}`}>
                  <th scope="row">
                    {t(`sidecars.dataset.${dataset.id}`, { defaultValue: dataset.id })}
                  </th>
                  <td>{dataset.version ?? t("sidecars.none")}</td>
                  <td>{formatNumber(dataset.entity_count)}</td>
                  <td>
                    {dataset.loaded_at === null
                      ? t("sidecars.none")
                      : formatDate(dataset.loaded_at, LOADED_AT)}
                  </td>
                  <td>
                    <span data-testid={`sidecar-status-${dataset.id}`}>
                      {t(`sidecars.status.${dataset.status}`)}
                    </span>
                    {dataset.in_index === false && (
                      <p className={HELP} data-testid={`sidecar-not-in-index-${dataset.id}`}>
                        {t("sidecars.not_in_index")}
                      </p>
                    )}
                    {failure !== null && (
                      <p className={ERROR}>
                        {t("sidecars.last_failure", {
                          version: failure.version,
                          code: failure.code,
                        })}
                      </p>
                    )}
                  </td>
                  <td>
                    <div className="flex flex-col items-start gap-2">
                      <button
                        type="button"
                        className={SECONDARY_BUTTON}
                        aria-expanded={loading === dataset.id}
                        disabled={dataset.status === "loading"}
                        onClick={() => setLoading(loading === dataset.id ? null : dataset.id)}
                      >
                        {t("sidecars.load_version")}
                      </button>
                      {loading === dataset.id && (
                        <SidecarLoadForm dataset={dataset} onDone={() => setLoading(null)} />
                      )}
                      <SidecarUnload dataset={dataset} />
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </div>
  );
}
