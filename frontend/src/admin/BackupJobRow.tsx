import { useState } from "react";
import { useTranslation } from "react-i18next";

import { type BackupJob, useBackupJob } from "../api/hooks/backups.ts";
import {
  BADGE_ACTIVE,
  BADGE_DANGER,
  BADGE_NEUTRAL,
  BADGE_SUCCESS,
  SECONDARY_BUTTON,
} from "../app/styles.ts";
import { useFormatters } from "../i18n/useFormatters.ts";
import { ERROR, HELP } from "../widgets/styles.ts";

const WHEN: Intl.DateTimeFormatOptions = { dateStyle: "short", timeStyle: "short" };
const STATUS_CLASS: Record<BackupJob["status"], string> = {
  queued: BADGE_NEUTRAL,
  running: BADGE_ACTIVE,
  succeeded: BADGE_SUCCESS,
  failed: BADGE_DANGER,
};

function text(value: unknown): string | null {
  return typeof value === "string" && value !== "" ? value : null;
}

function count(value: unknown): number | null {
  return typeof value === "number" ? value : null;
}

/** What a finished job found, in words: the backup's label and counts, or the check's result. */
function Outcome({ job }: { job: BackupJob }) {
  const { t } = useTranslation("admin");
  const details = job.details;
  const label = text(details.label);
  const error = text(details.error);
  const records = count(details.records);
  const restored = count(details.restored_records);
  const expected = count(details.expected_records);
  return (
    <div className="flex flex-col gap-1">
      {label !== null && <span>{t("backups.outcome.label", { label })}</span>}
      {job.kind !== "verify" && records !== null && (
        <span>{t("backups.outcome.records", { count: records })}</span>
      )}
      {job.kind === "verify" && restored !== null && (
        <span data-testid="restored-records">
          {expected === null
            ? t("backups.outcome.restored", { count: restored })
            : t(
                details.records_match === true
                  ? "backups.outcome.restored_match"
                  : "backups.outcome.restored_mismatch",
                { restored, expected },
              )}
        </span>
      )}
      {job.kind === "verify" && details.revision_matches === true && (
        <span>{t("backups.outcome.schema_ok")}</span>
      )}
      {job.kind === "verify" && text(details.cleanup) === "removed" && (
        <span>{t("backups.outcome.cleaned")}</span>
      )}
      {error !== null && (
        <span className={ERROR}>{t(`backups.error.${error}`, { defaultValue: error })}</span>
      )}
      {job.checksum !== null && (
        <span className="break-all font-mono text-xs text-ink-muted">{job.checksum}</span>
      )}
    </div>
  );
}

/** The log of one job, read when it is shown. */
function JobLog({ id }: { id: string }) {
  const { t } = useTranslation("admin");
  const job = useBackupJob(id, true);
  if (job.isPending) {
    return <p className={HELP}>{t("backups.log_loading")}</p>;
  }
  if (job.isError) {
    return <p className={ERROR}>{t("backups.log_failed")}</p>;
  }
  return (
    <pre
      className="whitespace-pre-wrap break-all rounded-control border border-line bg-sunken p-2 text-xs text-ink"
      data-testid="backup-log"
    >
      {job.data.log ?? t("backups.no_log")}
    </pre>
  );
}

/** One row of the job table, with a "Show log" disclosure below it. */
export function BackupJobRow({ job }: { job: BackupJob }) {
  const { t } = useTranslation("admin");
  const { formatDate } = useFormatters();
  const [open, setOpen] = useState(false);
  const type = text(job.details.backup_type) ?? text(job.details.requested_type);
  const logId = `backup-log-${job.id}`;
  return (
    <>
      <tr data-testid={`backup-job-${job.id}`}>
        <td>{formatDate(job.created_at, WHEN)}</td>
        <td>
          {t(`backups.kind.${job.kind}`)}
          {type !== null && job.kind !== "verify" && (
            <span className="block text-ink-muted">
              {t(`backups.type.${type}`, { defaultValue: type })}
            </span>
          )}
        </td>
        <td>
          <span className={STATUS_CLASS[job.status]} data-testid="backup-status">
            {t(`backups.status.${job.status}`)}
          </span>
        </td>
        <td>{job.finished_at === null ? t("backups.none") : formatDate(job.finished_at, WHEN)}</td>
        <td>
          <Outcome job={job} />
        </td>
        <td>{job.reason ?? t(`backups.trigger.${text(job.details.trigger) ?? "schedule"}`)}</td>
        <td>
          <button
            type="button"
            className={SECONDARY_BUTTON}
            aria-expanded={open}
            aria-controls={open ? logId : undefined}
            onClick={() => setOpen(!open)}
          >
            {t(open ? "backups.hide_log" : "backups.show_log")}
          </button>
        </td>
      </tr>
      {open && (
        <tr id={logId}>
          <td colSpan={7}>
            <JobLog id={job.id} />
          </td>
        </tr>
      )}
    </>
  );
}
