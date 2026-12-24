import { useTranslation } from "react-i18next";

import { useBackups } from "../api/hooks/backups.ts";
import { MESSAGE_WARNING, PAGE_HEADING, SECTION_HEADING, TABLE_CARD } from "../app/styles.ts";
import { useDocumentTitle } from "../app/useDocumentTitle.ts";
import { ERROR, HELP } from "../widgets/styles.ts";
import { BackupJobRow } from "./BackupJobRow.tsx";
import { BackupRequestForm } from "./BackupRequestForm.tsx";

const JOBS_HEADING_ID = "backup-jobs-heading";
const BACKUP = "backup";
const VERIFY = "verify";

/**
 * `/admin/backups`: pgBackRest backups (Phase 2 Step 2.19), for users with `manage_backups`.
 * "Back up now" starts an on-demand backup and "Check the newest backup" restores it into a
 * scratch cluster and checks it, each with a required reason; the table lists the newest
 * scheduled, on-demand and check runs with their status, result and log, and refreshes while one
 * runs. On a server without `LAE_BACKUP_STANZA` the page says so and offers no request.
 */
export function BackupsPage() {
  const { t } = useTranslation("admin");
  useDocumentTitle(t("backups.title"));
  const backups = useBackups();
  const configured = backups.data?.configured ?? false;

  return (
    <div className="flex flex-col gap-4">
      <h1 className={PAGE_HEADING}>{t("backups.title")}</h1>
      <p className="max-w-prose text-ink-muted">{t("backups.intro")}</p>
      {backups.isError && <p className={ERROR}>{t("backups.list_failed")}</p>}
      {backups.isPending && <p className={HELP}>{t("backups.list_loading")}</p>}
      {backups.data !== undefined && !configured && (
        <p className={MESSAGE_WARNING} data-testid="backups-not-configured">
          {t("backups.not_configured")}
        </p>
      )}
      {backups.data !== undefined && (
        <div className="grid gap-4 md:grid-cols-2">
          <BackupRequestForm run={BACKUP} disabled={!configured} />
          <BackupRequestForm run={VERIFY} disabled={!configured} />
        </div>
      )}
      {backups.data !== undefined && (
        <section aria-labelledby={JOBS_HEADING_ID} className="flex flex-col gap-2">
          <h2 id={JOBS_HEADING_ID} className={SECTION_HEADING}>
            {t("backups.jobs_title")}
          </h2>
          {backups.data.jobs.length === 0 ? (
            <p className={HELP}>{t("backups.no_jobs")}</p>
          ) : (
            <table className={TABLE_CARD} data-testid="backup-jobs">
              <caption className="sr-only">{t("backups.caption")}</caption>
              <thead>
                <tr>
                  <th scope="col">{t("backups.column.requested")}</th>
                  <th scope="col">{t("backups.column.kind")}</th>
                  <th scope="col">{t("backups.column.status")}</th>
                  <th scope="col">{t("backups.column.finished")}</th>
                  <th scope="col">{t("backups.column.result")}</th>
                  <th scope="col">{t("backups.column.reason")}</th>
                  <th scope="col">{t("backups.column.log")}</th>
                </tr>
              </thead>
              <tbody>
                {backups.data.jobs.map((job) => (
                  <BackupJobRow key={job.id} job={job} />
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}
    </div>
  );
}
