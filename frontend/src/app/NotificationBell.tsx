import { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { type Notification, useMarkRead, useNotifications } from "../api/hooks/collab.ts";
import { useUserNames } from "../api/hooks/users.ts";
import { useFormatters } from "../i18n/useFormatters.ts";
import { SECONDARY_BUTTON, STANDALONE_LINK } from "./styles.ts";

/** The event types the bell has a message for; any other reads as `notifications.event.other`. */
const KNOWN_EVENTS = new Set([
  "record_published",
  "record_deleted",
  "record_merged",
  "record_unmerged",
  "batch_committed",
  "batch_reverted",
  "mention",
  "draft_started",
  "draft_expiring",
]);

function text(payload: Record<string, unknown>, key: string): string | null {
  const value = payload[key];
  return typeof value === "string" ? value : null;
}

/** Where a notification leads: the record (and, for a mention, its thread), if there is one. */
export function notificationLink(item: Notification): string | null {
  const recordId = text(item.payload, "record_id");
  if (recordId === null || item.event_type === "record_deleted") {
    return null;
  }
  const threadId = text(item.payload, "thread_id");
  const target = item.event_type === "record_merged" ? text(item.payload, "target_id") : null;
  const path = `/edit/${target ?? recordId}`;
  return threadId === null ? path : `${path}#thread-${threadId}`;
}

/**
 * The header's notification bell (Step 2.9): the unread count, and on demand the latest
 * notifications with a link to what each is about. Polled every minute and when the window
 * regains focus. A notification is marked read when its link is followed or its "Mark read"
 * button is pressed. Payloads are ids and numbers: the text comes from locale keys, the people
 * from `GET /api/users/names`.
 */
export function NotificationBell() {
  const { t } = useTranslation("common");
  const { formatRelative } = useFormatters();
  const panelId = useId();
  const [open, setOpen] = useState(false);
  const notifications = useNotifications(true);
  const markRead = useMarkRead();
  const items = notifications.data?.items ?? [];
  const unread = notifications.data?.unread ?? 0;
  const actors = useUserNames(
    items.map((item) => text(item.payload, "actor_id")).filter((id) => id !== null),
  );

  const message = (item: Notification) => {
    const actorId = text(item.payload, "actor_id");
    const actor =
      actorId === null
        ? t("notifications.system")
        : (actors.data?.[actorId] ?? t("notifications.someone"));
    const event = KNOWN_EVENTS.has(item.event_type) ? item.event_type : "other";
    return t(`notifications.event.${event}`, {
      actor,
      version: item.payload.version,
      count: typeof item.payload.written === "number" ? item.payload.written : 0,
      when:
        typeof item.payload.expires_at === "string" ? formatRelative(item.payload.expires_at) : "",
    });
  };

  return (
    <div className="relative">
      <button
        type="button"
        className={SECONDARY_BUTTON}
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((shown) => !shown)}
        data-testid="notification-bell"
      >
        {t("notifications.button")}
        {unread > 0 && (
          <span
            className="ms-2 rounded-full bg-blue-700 px-2 text-sm text-white"
            data-testid="notification-count"
          >
            <span className="sr-only">{t("notifications.unread", { count: unread })}</span>
            <span aria-hidden="true">{unread}</span>
          </span>
        )}
      </button>
      <div
        id={panelId}
        hidden={!open}
        className="absolute end-0 z-20 mt-2 w-80 rounded border border-slate-300 bg-white p-3 shadow-lg"
      >
        <h2 className="mb-2 font-semibold text-slate-900">{t("notifications.heading")}</h2>
        {notifications.isError && <p className="text-red-800">{t("notifications.load_error")}</p>}
        {items.length === 0 && !notifications.isError && (
          <p className="text-slate-700">{t("notifications.empty")}</p>
        )}
        <ul className="flex flex-col gap-2" data-testid="notification-list">
          {items.map((item) => {
            const link = notificationLink(item);
            const isUnread = item.read_at === null;
            return (
              <li
                key={item.id}
                className={`rounded px-2 py-1 ${isUnread ? "bg-blue-50" : ""}`}
                data-event={item.event_type}
                data-unread={isUnread}
              >
                <p className="text-slate-900">
                  {isUnread && <span className="sr-only">{t("notifications.new")} </span>}
                  {message(item)}
                </p>
                <p className="text-sm text-slate-700">{formatRelative(item.created_at)}</p>
                <div className="flex flex-wrap gap-2">
                  {link !== null && (
                    <Link
                      to={link}
                      className={STANDALONE_LINK}
                      onClick={() => {
                        if (isUnread) {
                          markRead.mutate(item.id);
                        }
                        setOpen(false);
                      }}
                    >
                      {t("notifications.open")}
                    </Link>
                  )}
                  {isUnread && (
                    <button
                      type="button"
                      className={SECONDARY_BUTTON}
                      onClick={() => markRead.mutate(item.id)}
                    >
                      {t("notifications.mark_read")}
                    </button>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      </div>
    </div>
  );
}
