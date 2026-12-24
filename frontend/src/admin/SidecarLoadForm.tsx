import { type FormEvent, useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { PRIMARY_BUTTON } from "../app/styles.ts";
import { useErrorMessage } from "../app/useErrorMessage.ts";
import { ERROR, FIELD, HELP, INPUT, LABEL } from "../widgets/styles.ts";
import { type SidecarDataset, useLoadSidecar } from "./useSidecars.ts";

/**
 * Load a version of one sidecar dataset: a version name, and either a JSONL file to upload or the
 * path of one already on the server (inside `LAE_SIDECAR_DIR`); "Delete entities the new version
 * lacks" is the API's `prune`. The server accepts the load at once and runs it afterwards.
 */
export function SidecarLoadForm({
  dataset,
  onDone,
}: {
  dataset: SidecarDataset;
  onDone: () => void;
}) {
  const { t } = useTranslation("admin");
  const errorMessage = useErrorMessage();
  const ids = useId();
  const [version, setVersion] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [path, setPath] = useState("");
  const [prune, setPrune] = useState(false);
  const loader = useLoadSidecar();
  const ready = version.trim() !== "" && (file !== null || path.trim() !== "");

  const submit = (event: FormEvent) => {
    event.preventDefault();
    loader.mutate(
      { id: dataset.id, version: version.trim(), file, path: path.trim(), prune },
      { onSuccess: onDone },
    );
  };

  return (
    <form
      className="flex flex-col gap-2 rounded-control border border-line bg-sunken p-3"
      onSubmit={submit}
      aria-label={t("sidecars.load_form", {
        dataset: t(`sidecars.dataset.${dataset.id}`, { defaultValue: dataset.id }),
      })}
    >
      <div className={FIELD}>
        <label htmlFor={`${ids}-version`} className={LABEL}>
          {t("sidecars.version")}
        </label>
        <input
          id={`${ids}-version`}
          className={INPUT}
          value={version}
          required
          onChange={(event) => setVersion(event.target.value)}
          aria-describedby={`${ids}-version-help`}
        />
        <p id={`${ids}-version-help`} className={HELP}>
          {t("sidecars.version_help")}
        </p>
      </div>
      <div className={FIELD}>
        <label htmlFor={`${ids}-file`} className={LABEL}>
          {t("sidecars.file")}
        </label>
        <input
          id={`${ids}-file`}
          type="file"
          accept=".jsonl,.gz,application/x-ndjson,application/gzip"
          className={INPUT}
          onChange={(event) => setFile(event.target.files?.[0] ?? null)}
        />
      </div>
      <div className={FIELD}>
        <label htmlFor={`${ids}-path`} className={LABEL}>
          {t("sidecars.path")}
        </label>
        <input
          id={`${ids}-path`}
          className={INPUT}
          value={path}
          disabled={file !== null}
          onChange={(event) => setPath(event.target.value)}
          aria-describedby={`${ids}-path-help`}
        />
        <p id={`${ids}-path-help`} className={HELP}>
          {t("sidecars.path_help")}
        </p>
      </div>
      <label className="flex min-h-6 items-center gap-2 text-sm">
        <input
          type="checkbox"
          className="min-h-6 min-w-6"
          checked={prune}
          onChange={(event) => setPrune(event.target.checked)}
        />
        {t("sidecars.prune")}
      </label>
      <div>
        <button type="submit" className={PRIMARY_BUTTON} disabled={!ready || loader.isPending}>
          {t("sidecars.start_load")}
        </button>
      </div>
      {loader.isError && (
        <p className={ERROR}>{errorMessage(loader.error) ?? t("sidecars.load_failed")}</p>
      )}
    </form>
  );
}
