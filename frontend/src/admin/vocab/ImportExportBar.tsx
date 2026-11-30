import { type FormEvent, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { ApiError } from "../../api/client.ts";
import { SECONDARY_BUTTON } from "../../app/styles.ts";
import { useErrorMessage } from "../../app/useErrorMessage.ts";
import { ERROR, HELP, LABEL } from "../../widgets/styles.ts";
import { ProblemList } from "./ProblemList.tsx";
import { exportVocabularies, useImportVocabularies } from "./useVocabAdmin.ts";

/** The file name the browser saves an export under. */
export const EXPORT_FILE = "vocab-export.zip";

/**
 * **Import YAML** (`POST /api/vocab/import`: Value Set `*.yaml` files, or zip archives of them,
 * as `lae vocab import` takes them) and **Export YAML** (`GET /api/vocab/export`: the registry
 * as a zip archive in the layout of `profiles/vocab/`).
 */
export function ImportExportBar({ onImported }: { onImported: () => void }) {
  const { t } = useTranslation("vocab_admin");
  const errorMessage = useErrorMessage();
  const ids = useId();
  const input = useRef<HTMLInputElement>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [exporting, setExporting] = useState(false);
  const [exportFailed, setExportFailed] = useState(false);
  const importer = useImportVocabularies();

  const onImport = (event: FormEvent) => {
    event.preventDefault();
    importer.mutate(files, {
      onSuccess: () => {
        setFiles([]);
        if (input.current !== null) {
          input.current.value = "";
        }
        onImported();
      },
    });
  };
  const onExport = () => {
    setExporting(true);
    setExportFailed(false);
    exportVocabularies()
      .then((blob) => {
        const url = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = url;
        link.download = EXPORT_FILE;
        link.click();
        URL.revokeObjectURL(url);
      })
      .catch(() => setExportFailed(true))
      .finally(() => setExporting(false));
  };
  const summary = importer.data;

  return (
    <div className="flex flex-col gap-2 rounded border border-slate-300 p-3">
      <div className="flex flex-wrap items-end gap-3">
        <form className="flex flex-wrap items-end gap-2" onSubmit={onImport}>
          <div className="flex flex-col gap-1">
            <label htmlFor={`${ids}-files`} className={LABEL}>
              {t("import.files")}
            </label>
            <input
              ref={input}
              id={`${ids}-files`}
              type="file"
              multiple
              accept=".yaml,.yml,.zip"
              aria-describedby={`${ids}-help`}
              className="min-h-6 text-sm"
              onChange={(event) => {
                importer.reset();
                setFiles([...(event.target.files ?? [])]);
              }}
            />
          </div>
          <button
            type="submit"
            className={SECONDARY_BUTTON}
            disabled={files.length === 0 || importer.isPending}
          >
            {t("import.button")}
          </button>
        </form>
        <button type="button" className={SECONDARY_BUTTON} disabled={exporting} onClick={onExport}>
          {t("export.button")}
        </button>
      </div>
      <p id={`${ids}-help`} className={HELP}>
        {t("import.help")}
      </p>
      {summary !== undefined && (
        <p className={HELP}>
          {t("import.done", {
            created: summary.created.length,
            updated: summary.updated.length,
            unchanged: summary.unchanged,
          })}
        </p>
      )}
      {importer.error !== null && (
        <div className={ERROR}>
          <p>{errorMessage(importer.error) ?? t("import.failed")}</p>
          {importer.error instanceof ApiError && <ProblemList params={importer.error.params} />}
        </div>
      )}
      {exportFailed && <p className={ERROR}>{t("export.failed")}</p>}
    </div>
  );
}
