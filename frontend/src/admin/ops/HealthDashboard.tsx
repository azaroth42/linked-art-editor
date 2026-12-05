import { type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import {
  type AdminHealth,
  type Daemon,
  type FailedEvent,
  type RebuildState,
  useAdminHealth,
  useQLeverAdmin,
  useRequestRebuild,
  useRetryDeadLetter,
  useRollbackIndex,
  useRunDaemon,
  useSkipDeadLetter,
} from "../../api/hooks/ops.ts";
import { PAGE_HEADING, SECONDARY_BUTTON, STANDALONE_LINK } from "../../app/styles.ts";
import { useDocumentTitle } from "../../app/useDocumentTitle.ts";
import { useErrorMessage } from "../../app/useErrorMessage.ts";
import { useFormatters } from "../../i18n/useFormatters.ts";
import { ERROR, HELP } from "../../widgets/styles.ts";
import { SETTINGS_PATH } from "./opsPaths.ts";

type ComponentStatus = AdminHealth["postgres"]["status"];

const STATUS_CLASS: Record<ComponentStatus, string> = {
  ok: "border-green-700 bg-green-50 text-green-900",
  degraded: "border-amber-600 bg-amber-50 text-amber-900",
  error: "border-red-700 bg-red-50 text-red-900",
  not_configured: "border-slate-400 bg-slate-50 text-slate-800",
};

const PANEL = "flex flex-col gap-2 rounded border border-slate-300 p-4";
const PANEL_HEADING = "text-lg font-semibold text-slate-900";
const TABLE = "w-full border-collapse text-start text-sm";
const CELL = "border-b border-slate-200 px-2 py-1 text-start align-top";
const WHEN: Intl.DateTimeFormatOptions = { dateStyle: "short", timeStyle: "short" };
const CHECKED: Intl.DateTimeFormatOptions = { timeStyle: "medium" };
const MAINTENANCE_HEADING_ID = "panel-maintenance";
const TERMINAL_PHASES: ReadonlySet<RebuildState["phase"]> = new Set([
  "done",
  "failed",
  "rolled_back",
]);

/** The status of a component in words (and colour, never colour alone). */
function StatusBadge({ status }: { status: ComponentStatus }) {
  const { t } = useTranslation("admin");
  return (
    <span
      className={`inline-flex w-fit items-center rounded border px-2 py-0.5 text-sm font-medium ${STATUS_CLASS[status]}`}
      data-testid="status"
    >
      {t(`health.status.${status}`)}
    </span>
  );
}

function Panel({
  title,
  status,
  children,
}: {
  title: string;
  status?: ComponentStatus;
  children: ReactNode;
}) {
  const id = `panel-${title.replace(/\W+/g, "-").toLowerCase()}`;
  return (
    <section aria-labelledby={id} className={PANEL}>
      <div className="flex flex-wrap items-center gap-3">
        <h2 id={id} className={PANEL_HEADING}>
          {title}
        </h2>
        {status !== undefined && <StatusBadge status={status} />}
      </div>
      {children}
    </section>
  );
}

function QLeverPanel({ qlever }: { qlever: AdminHealth["qlever"] }) {
  const { t } = useTranslation("admin");
  const { formatNumber } = useFormatters();
  const delta = qlever.delta_triples;
  const over = delta !== null && delta >= qlever.rebuild_threshold;
  return (
    <Panel title={t("health.qlever.title")} status={qlever.status}>
      {delta === null ? (
        <p className={HELP}>{t("health.qlever.delta_unknown")}</p>
      ) : (
        <>
          <label className="flex flex-col gap-1 text-sm text-slate-900">
            {t("health.qlever.delta", {
              delta: formatNumber(delta),
              threshold: formatNumber(qlever.rebuild_threshold),
            })}
            <meter
              min={0}
              max={qlever.rebuild_threshold}
              high={qlever.rebuild_threshold * 0.8}
              value={Math.min(delta, qlever.rebuild_threshold)}
              className="w-full"
            />
          </label>
          {over && <p className="font-medium text-amber-900">{t("health.qlever.rebuild_due")}</p>}
        </>
      )}
    </Panel>
  );
}

/** A stored `{code, params}` error (a rebuild's) in the reader's language. */
function useStoredError(): (error: { [key: string]: unknown } | null | undefined) => string {
  const { t } = useTranslation("errors");
  return (error) => {
    if (error === null || error === undefined || typeof error.code !== "string") return "";
    const params = (error.params ?? {}) as Record<string, unknown>;
    return t(`errors:${error.code}`, { ...params, defaultValue: error.code });
  };
}

/**
 * The blue/green rebuild panel (Step 2.18): the active and previous index, the current rebuild,
 * Rebuild now (writes `requested`; the scheduler runs it), Roll back (while the previous index
 * serves) and the last three finished rebuilds.
 */
function RebuildPanel() {
  const { t } = useTranslation("admin");
  const { formatDate } = useFormatters();
  const errorMessage = useErrorMessage();
  const storedError = useStoredError();
  const state = useQLeverAdmin();
  const request = useRequestRebuild();
  const rollback = useRollbackIndex();
  const [reason, setReason] = useState("");
  const data = state.data;
  const current: RebuildState | null = data?.current ?? null;
  const running = current !== null && !TERMINAL_PHASES.has(current.phase);
  const previous = data?.previous ?? null;
  const stoppedAt = previous?.stopped_at ?? null;
  const canRollBack = previous !== null && stoppedAt === null && !running;
  const failure = request.error ?? rollback.error;
  return (
    <Panel title={t("health.rebuild.title")}>
      {state.isError && (
        <p className={ERROR} role="alert">
          {errorMessage(state.error) ?? t("health.rebuild.load_failed")}
        </p>
      )}
      {data === undefined ? (
        !state.isError && <p className={HELP}>{t("health.rebuild.loading")}</p>
      ) : (
        <>
          <p className="text-sm text-slate-900" data-testid="active-index">
            {data.active === null
              ? t("health.rebuild.active_unreadable", { error: data.active_error ?? "" })
              : !data.active.url
                ? t("health.rebuild.active_none")
                : data.active.generation === 0
                  ? t("health.rebuild.active_legacy", { url: data.active.url })
                  : t("health.rebuild.active", {
                      generation: data.active.generation,
                      url: data.active.url,
                    })}
            {data.active?.swapped_at &&
              ` ${t("health.rebuild.swapped_at", { time: formatDate(data.active.swapped_at, WHEN) })}`}
          </p>
          {previous !== null && (
            <p className="text-sm text-slate-900" data-testid="previous-index">
              {t("health.rebuild.previous", {
                generation: previous.generation,
                url: previous.url,
                state:
                  stoppedAt === null
                    ? t("health.rebuild.previous_serving", {
                        time: formatDate(previous.stop_after, WHEN),
                      })
                    : t("health.rebuild.previous_stopped", {
                        time: formatDate(stoppedAt, WHEN),
                      }),
              })}
            </p>
          )}
          {current === null ? (
            <p className={HELP}>{t("health.rebuild.no_rebuild")}</p>
          ) : (
            <div className="text-sm text-slate-900" data-testid="current-rebuild">
              <p>
                {t("health.rebuild.current", {
                  phase: t(`health.rebuild.phase.${current.phase}`),
                  trigger: t(`health.rebuild.trigger.${current.trigger}`),
                  time: formatDate(current.requested_at, WHEN),
                })}
                {current.replayed_through !== null &&
                  ` ${t("health.rebuild.replayed", { event: current.replayed_through })}`}
              </p>
              {current.error !== null && (
                <p className="text-red-900">{storedError(current.error)}</p>
              )}
            </div>
          )}
          <div className="flex flex-wrap items-end gap-2">
            <label className="flex flex-col gap-1 text-sm text-slate-900">
              {t("health.rebuild.reason")}
              <input
                type="text"
                className="rounded border border-slate-400 px-2 py-1"
                value={reason}
                maxLength={500}
                onChange={(event) => setReason(event.target.value)}
              />
            </label>
            <button
              type="button"
              className={SECONDARY_BUTTON}
              disabled={running || request.isPending}
              onClick={() => request.mutate(reason.trim() === "" ? null : reason.trim())}
            >
              {t("health.rebuild.request")}
            </button>
            <button
              type="button"
              className={SECONDARY_BUTTON}
              disabled={!canRollBack || rollback.isPending}
              onClick={() => rollback.mutate()}
            >
              {t("health.rebuild.rollback")}
            </button>
          </div>
          {request.isSuccess && (
            <p className={HELP} role="status">
              {t("health.rebuild.requested")}
            </p>
          )}
          {rollback.isSuccess && (
            <p className={HELP} role="status">
              {t("health.rebuild.rolled_back", { generation: rollback.data.generation })}
            </p>
          )}
          {failure !== null && (
            <p className={ERROR} role="alert">
              {errorMessage(failure) ?? t("health.action_failed")}
            </p>
          )}
          {data.recent.length > 0 && (
            <div className="overflow-x-auto">
              <table className={TABLE}>
                <caption className="text-start text-sm font-medium text-slate-900">
                  {t("health.rebuild.recent")}
                </caption>
                <thead>
                  <tr>
                    <th scope="col" className={CELL}>
                      {t("health.rebuild.col.finished")}
                    </th>
                    <th scope="col" className={CELL}>
                      {t("health.rebuild.col.phase")}
                    </th>
                    <th scope="col" className={CELL}>
                      {t("health.rebuild.col.trigger")}
                    </th>
                    <th scope="col" className={CELL}>
                      {t("health.rebuild.col.error")}
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {data.recent.map((entry) => {
                    const rebuild = entry.rebuild ?? {};
                    const phase = typeof rebuild.phase === "string" ? rebuild.phase : "";
                    const trigger = typeof rebuild.trigger === "string" ? rebuild.trigger : "";
                    return (
                      <tr key={`${entry.at}-${String(rebuild.id)}`}>
                        <td className={CELL}>{formatDate(entry.at, WHEN)}</td>
                        <td className={CELL}>
                          {phase && t(`health.rebuild.phase.${phase}`, phase)}
                        </td>
                        <td className={CELL}>
                          {trigger && t(`health.rebuild.trigger.${trigger}`, trigger)}
                        </td>
                        <td className={`${CELL} break-all`}>
                          {storedError(rebuild.error as { [key: string]: unknown } | null)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </Panel>
  );
}

function DeadLetterRow({ event }: { event: FailedEvent }) {
  const { t } = useTranslation("admin");
  const { formatDate } = useFormatters();
  const errorMessage = useErrorMessage();
  const retry = useRetryDeadLetter();
  const skip = useSkipDeadLetter();
  const failure = retry.error ?? skip.error;
  return (
    <tr>
      <td className={CELL}>{event.id}</td>
      <td className={CELL}>
        <Link to={`/edit/${event.record_id}`} className={STANDALONE_LINK}>
          {event.record_id}
        </Link>
      </td>
      <td className={CELL}>
        {event.kind}
        {event.catch_up && ` (${t("health.sync.catch_up")})`}
      </td>
      <td className={CELL}>{formatDate(event.created_at, WHEN)}</td>
      <td className={`${CELL} break-all`}>{event.last_error ?? ""}</td>
      <td className={CELL}>
        {!event.latest
          ? t("health.sync.healed")
          : event.skipped
            ? t("health.sync.skipped")
            : t("health.sync.open")}
      </td>
      <td className={CELL}>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            className={SECONDARY_BUTTON}
            disabled={!event.latest || retry.isPending}
            onClick={() => retry.mutate(event.id)}
          >
            {t("health.sync.retry")}
          </button>
          <button
            type="button"
            className={SECONDARY_BUTTON}
            disabled={event.skipped || !event.latest || skip.isPending}
            onClick={() => skip.mutate(event.id)}
          >
            {t("health.sync.skip")}
          </button>
        </div>
        {failure !== null && (
          <p className={ERROR} role="alert">
            {errorMessage(failure) ?? t("health.action_failed")}
          </p>
        )}
      </td>
    </tr>
  );
}

function SyncPanel({ sync }: { sync: AdminHealth["sync"] }) {
  const { t } = useTranslation("admin");
  const { formatNumber } = useFormatters();
  return (
    <Panel title={t("health.sync.title")} status={sync.status}>
      {sync.pending !== null && (
        <p className="text-sm text-slate-900">
          {t("health.sync.counts", {
            pending: formatNumber(sync.pending),
            failed: formatNumber(sync.failed ?? 0),
            open: formatNumber(sync.open_failed ?? 0),
            lag: formatNumber(sync.lag_seconds ?? 0, { maximumFractionDigits: 1 }),
          })}
        </p>
      )}
      {sync.failed_events.length === 0 ? (
        <p className={HELP}>{t("health.sync.no_dead_letters")}</p>
      ) : (
        <div className="overflow-x-auto">
          <table className={TABLE}>
            <caption className="sr-only">{t("health.sync.dead_letters")}</caption>
            <thead>
              <tr>
                <th scope="col" className={CELL}>
                  {t("health.sync.col.id")}
                </th>
                <th scope="col" className={CELL}>
                  {t("health.sync.col.record")}
                </th>
                <th scope="col" className={CELL}>
                  {t("health.sync.col.kind")}
                </th>
                <th scope="col" className={CELL}>
                  {t("health.sync.col.created")}
                </th>
                <th scope="col" className={CELL}>
                  {t("health.sync.col.error")}
                </th>
                <th scope="col" className={CELL}>
                  {t("health.sync.col.state")}
                </th>
                <th scope="col" className={CELL}>
                  {t("health.sync.col.actions")}
                </th>
              </tr>
            </thead>
            <tbody>
              {sync.failed_events.map((event) => (
                <DeadLetterRow key={event.id} event={event} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}

function RoomsPanel({ rooms }: { rooms: AdminHealth["rooms"] }) {
  const { t } = useTranslation("admin");
  const { formatNumber } = useFormatters();
  return (
    <Panel title={t("health.rooms.title")} status={rooms.status}>
      <p className="text-sm text-slate-900">
        {t("health.rooms.counts", {
          rooms: formatNumber(rooms.rooms.length),
          sockets: formatNumber(rooms.rooms.reduce((sum, room) => sum + room.connections, 0)),
          system: formatNumber(rooms.system_sockets ?? 0),
        })}
      </p>
      {rooms.rooms.length > 0 && (
        <div className="overflow-x-auto">
          <table className={TABLE}>
            <caption className="sr-only">{t("health.rooms.title")}</caption>
            <thead>
              <tr>
                <th scope="col" className={CELL}>
                  {t("health.rooms.col.record")}
                </th>
                <th scope="col" className={CELL}>
                  {t("health.rooms.col.connections")}
                </th>
                <th scope="col" className={CELL}>
                  {t("health.rooms.col.idle")}
                </th>
              </tr>
            </thead>
            <tbody>
              {rooms.rooms.map((room) => (
                <tr key={room.record_id}>
                  <td className={CELL}>
                    <Link to={`/edit/${room.record_id}`} className={STANDALONE_LINK}>
                      {room.record_id}
                    </Link>
                  </td>
                  <td className={CELL}>{formatNumber(room.connections)}</td>
                  <td className={CELL}>
                    {formatNumber(room.idle_seconds, { maximumFractionDigits: 0 })}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}

function DaemonRow({ daemon }: { daemon: Daemon }) {
  const { t } = useTranslation("admin");
  const { formatDate, formatNumber } = useFormatters();
  const errorMessage = useErrorMessage();
  const run = useRunDaemon();
  const [started, setStarted] = useState(false);
  const when = (value: string | null) =>
    value === null ? t("health.daemons.never") : formatDate(value, WHEN);
  return (
    <tr>
      <th scope="row" className={CELL}>
        {daemon.name}
      </th>
      <td className={CELL}>{when(daemon.last_run)}</td>
      <td className={CELL}>
        {daemon.last_status === null
          ? ""
          : t(`health.daemons.status.${daemon.last_status}`, daemon.last_status)}
        {daemon.duration !== null &&
          ` (${t("health.daemons.seconds", { seconds: formatNumber(daemon.duration, { maximumFractionDigits: 1 }) })})`}
      </td>
      <td className={CELL}>{when(daemon.next_run)}</td>
      <td className={CELL}>
        <button
          type="button"
          className={SECONDARY_BUTTON}
          disabled={daemon.running_here || run.isPending}
          onClick={() =>
            run.mutate(daemon.name, {
              onSuccess: () => setStarted(true),
            })
          }
        >
          {t("health.daemons.run_now")}
        </button>
        {started && !run.isError && (
          <p className={HELP} role="status">
            {t("health.daemons.started")}
          </p>
        )}
        {run.isError && (
          <p className={ERROR} role="alert">
            {errorMessage(run.error) ?? t("health.action_failed")}
          </p>
        )}
      </td>
    </tr>
  );
}

function DaemonsPanel({ daemons }: { daemons: Daemon[] }) {
  const { t } = useTranslation("admin");
  return (
    <Panel title={t("health.daemons.title")}>
      <div className="overflow-x-auto">
        <table className={TABLE}>
          <caption className="sr-only">{t("health.daemons.title")}</caption>
          <thead>
            <tr>
              <th scope="col" className={CELL}>
                {t("health.daemons.col.name")}
              </th>
              <th scope="col" className={CELL}>
                {t("health.daemons.col.last_run")}
              </th>
              <th scope="col" className={CELL}>
                {t("health.daemons.col.status")}
              </th>
              <th scope="col" className={CELL}>
                {t("health.daemons.col.next_run")}
              </th>
              <th scope="col" className={CELL}>
                {t("health.daemons.col.actions")}
              </th>
            </tr>
          </thead>
          <tbody>
            {daemons.map((daemon) => (
              <DaemonRow key={daemon.name} daemon={daemon} />
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}

/**
 * `/admin/health`: the Health dashboard (Phase 2 Step 2.17), for users with `manage_system`.
 * Panels for PostgreSQL, QLever (its delta triples against `qlever_rebuild_threshold`), the
 * blue/green index rebuilds (Step 2.18), the sync worker's queue (dead letters with Retry and
 * Skip), the open rooms, the scheduler's jobs (Run Now) and maintenance mode. Refreshed every ten
 * seconds.
 */
export function HealthDashboard() {
  const { t } = useTranslation("admin");
  useDocumentTitle(t("health.title"));
  const { formatDate, formatNumber } = useFormatters();
  const errorMessage = useErrorMessage();
  const health = useAdminHealth();
  const data = health.data;

  return (
    <div className="flex flex-col gap-4">
      <h1 className={PAGE_HEADING}>{t("health.title")}</h1>
      {health.isError && (
        <p className={ERROR} role="alert">
          {errorMessage(health.error) ?? t("health.load_failed")}
        </p>
      )}
      {data === undefined ? (
        !health.isError && <p className={HELP}>{t("health.loading")}</p>
      ) : (
        <>
          <p className={HELP}>
            {t("health.checked_at", {
              time: formatDate(data.checked_at, CHECKED),
            })}
          </p>
          <section
            aria-labelledby={MAINTENANCE_HEADING_ID}
            className={`${PANEL} ${data.maintenance.maintenance_mode ? "border-amber-600 bg-amber-50" : ""}`}
          >
            <h2 id={MAINTENANCE_HEADING_ID} className={PANEL_HEADING}>
              {t("health.maintenance.title")}
            </h2>
            <p className="text-sm text-slate-900">
              {data.maintenance.maintenance_mode
                ? t("health.maintenance.on", {
                    count: data.maintenance.publishes_in_flight,
                    in_flight: formatNumber(data.maintenance.publishes_in_flight),
                  })
                : t("health.maintenance.off")}
            </p>
            <Link to={SETTINGS_PATH} className={STANDALONE_LINK}>
              {t("health.maintenance.settings_link")}
            </Link>
          </section>
          <div className="grid gap-4 md:grid-cols-2">
            <Panel title={t("health.postgres.title")} status={data.postgres.status}>
              {data.postgres.seconds !== null && data.postgres.seconds !== undefined && (
                <p className="text-sm text-slate-900">
                  {t("health.seconds", {
                    seconds: formatNumber(data.postgres.seconds, { maximumFractionDigits: 3 }),
                  })}
                </p>
              )}
            </Panel>
            <QLeverPanel qlever={data.qlever} />
          </div>
          <RebuildPanel />
          <SyncPanel sync={data.sync} />
          <RoomsPanel rooms={data.rooms} />
          <DaemonsPanel daemons={data.daemons} />
        </>
      )}
    </div>
  );
}
