import { type FormEvent, useId, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  type BackupJob,
  type BackupType,
  useStartBackup,
  useStartVerify,
} from "../api/hooks/backups.ts";
import { PRIMARY_BUTTON } from "../app/styles.ts";
import { useErrorMessage } from "../app/useErrorMessage.ts";
import { ERROR, FIELD, HELP, LABEL, SELECT, TEXTAREA } from "../widgets/styles.ts";

const TYPES: BackupType[] = ["incr", "diff", "full"];

/**
 * One of the Backups page's two requests: "Back up now" (a reason and a backup type) or "Check
 * the newest backup" (a reason). The reason is required and is kept with the job and in the
 * audit log. The run starts on the server and the job table shows its progress; a refused
 * request (another run in progress, backups not configured) shows its code's message.
 */
export function BackupRequestForm({
  run,
  disabled,
}: {
  run: "backup" | "verify";
  disabled: boolean;
}) {
  const { t } = useTranslation("admin");
  const errorMessage = useErrorMessage();
  const id = useId();
  const startBackup = useStartBackup();
  const startVerify = useStartVerify();
  const [reason, setReason] = useState("");
  const [type, setType] = useState<BackupType>("incr");
  const [blank, setBlank] = useState(false);
  const [started, setStarted] = useState<BackupJob | null>(null);
  const mutation = run === "backup" ? startBackup : startVerify;

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = reason.trim();
    setStarted(null);
    if (text === "") {
      setBlank(true);
      return;
    }
    setBlank(false);
    const onSuccess = (job: BackupJob) => {
      setStarted(job);
      setReason("");
    };
    if (run === "backup") {
      startBackup.mutate({ reason: text, type }, { onSuccess });
    } else {
      startVerify.mutate({ reason: text }, { onSuccess });
    }
  }

  const headingId = `${id}-heading`;
  const reasonId = `${id}-reason`;
  const helpId = `${id}-help`;
  return (
    <form
      aria-labelledby={headingId}
      className="flex flex-col gap-3 rounded border border-slate-300 p-4"
      onSubmit={submit}
      noValidate
    >
      <h2 id={headingId} className="text-lg font-semibold text-slate-900">
        {t(`backups.${run}.title`)}
      </h2>
      <p id={helpId} className={HELP}>
        {t(`backups.${run}.help`)}
      </p>
      <div className={FIELD}>
        <label htmlFor={reasonId} className={LABEL}>
          {t("backups.reason")}
        </label>
        <textarea
          id={reasonId}
          className={TEXTAREA}
          rows={2}
          maxLength={500}
          required
          aria-describedby={helpId}
          aria-invalid={blank}
          value={reason}
          disabled={disabled}
          onChange={(event) => setReason(event.target.value)}
        />
      </div>
      {run === "backup" && (
        <div className={FIELD}>
          <label htmlFor={`${id}-type`} className={LABEL}>
            {t("backups.type_label")}
          </label>
          <select
            id={`${id}-type`}
            className={SELECT}
            value={type}
            disabled={disabled}
            onChange={(event) => setType(event.target.value as BackupType)}
          >
            {TYPES.map((value) => (
              <option key={value} value={value}>
                {t(`backups.type.${value}`)}
              </option>
            ))}
          </select>
        </div>
      )}
      <div>
        <button type="submit" className={PRIMARY_BUTTON} disabled={disabled || mutation.isPending}>
          {t(`backups.${run}.submit`)}
        </button>
      </div>
      {blank && (
        <p className={ERROR} role="alert">
          {t("backups.reason_required")}
        </p>
      )}
      {mutation.isError && (
        <p className={ERROR} role="alert">
          {errorMessage(mutation.error) ?? t("backups.start_failed")}
        </p>
      )}
      {started !== null && (
        <p className="text-sm text-green-900" role="status">
          {t(`backups.${run}.started`)}
        </p>
      )}
    </form>
  );
}
