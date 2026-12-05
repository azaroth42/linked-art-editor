import { Suspense } from "react";
import { useTranslation } from "react-i18next";
import { Link, Outlet, useLocation } from "react-router";

import { IMPORT_PATH } from "../batch/importPaths.ts";
import { BACKUPS_PATH } from "../admin/backupPaths.ts";
import { HEALTH_PATH, SETTINGS_PATH } from "../admin/ops/opsPaths.ts";
import { useFormatters } from "../i18n/useFormatters.ts";
import { INBOX_PATH } from "../inbox/inboxPaths.ts";
import { SEARCH_PATH } from "../search/searchParams.ts";
import { CommandPalette } from "./CommandPalette.tsx";
import { LOGIN_PATH, loginPageUrl } from "./loginPaths.ts";
import { MaintenanceNotice } from "./MaintenanceNotice.tsx";
import { NotificationBell } from "./NotificationBell.tsx";
import { RequirePermission } from "./RequirePermission.tsx";
import { SECONDARY_BUTTON, STANDALONE_LINK } from "./styles.ts";
import { useAuth } from "./useAuth.ts";
import { useSystemChannel } from "./useSystemChannel.ts";

const MAIN_CONTENT_ID = "main-content";

/**
 * The layout of every SPA route: skip link, header with the user's session, and `<main>`. A
 * signed-in user also gets the navigation (Search, the Review Inbox for Editors and the
 * Vocabulary Manager and the Sidecar Dataset Manager for those who may use them), the command
 * palette (`Cmd+K` / `Ctrl+K`, or its header button) and the notification bell (Step 2.9).
 * Users with `manage_system` also get the Health dashboard and the system settings (Step
 * 2.17). Every signed-in user listens to `/ws/system` and sees the maintenance notice
 * ({@link MaintenanceNotice}).
 *
 * The page has its own `Suspense` boundary (issue #258). A page can suspend after it has shown,
 * typically when a part that mounts once its data arrives needs a translation namespace not
 * loaded yet. Without this boundary the nearest one is the root's (`main.tsx`), and React hides
 * everything under it, header included: an open command palette vanished and lost the keyboard
 * focus, so the keys typed next went nowhere. Now only the page waits; the header and its
 * dialogs stay.
 */
export function AppShell() {
  const { t } = useTranslation("common");
  const { formatList } = useFormatters();
  const { status, user, logout, loggingOut } = useAuth();
  const location = useLocation();
  const maintenance = useSystemChannel({ enabled: status === "authenticated" && user !== null });

  return (
    <div className="min-h-screen bg-white text-slate-900">
      <a
        href={`#${MAIN_CONTENT_ID}`}
        className="sr-only focus:not-sr-only focus:absolute focus:start-2 focus:top-2 focus:z-10 focus:rounded focus:bg-white focus:px-3 focus:py-2"
      >
        {t("app.skip_to_main")}
      </a>
      <header className="border-b border-slate-300 bg-slate-50">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3">
          <Link
            to="/"
            className="inline-flex min-h-6 items-center text-lg font-semibold text-slate-900"
          >
            {t("app.title")}
          </Link>
          {status === "authenticated" && user !== null && (
            <nav aria-label={t("nav.label")} className="flex flex-wrap items-center gap-x-4">
              <Link to={SEARCH_PATH} className={STANDALONE_LINK}>
                {t("nav.search")}
              </Link>
              <RequirePermission permission="publish">
                <Link to={INBOX_PATH} className={STANDALONE_LINK}>
                  {t("nav.inbox")}
                </Link>
              </RequirePermission>
              <RequirePermission permission="publish">
                <Link to={IMPORT_PATH} className={STANDALONE_LINK}>
                  {t("nav.import")}
                </Link>
              </RequirePermission>
              <RequirePermission permission="manage_vocabularies">
                <Link to="/admin/vocab" className={STANDALONE_LINK}>
                  {t("nav.vocab_manager")}
                </Link>
              </RequirePermission>
              <RequirePermission permission="manage_system">
                <Link to="/admin/sidecars" className={STANDALONE_LINK}>
                  {t("nav.sidecars")}
                </Link>
                <Link to={HEALTH_PATH} className={STANDALONE_LINK}>
                  {t("nav.health")}
                </Link>
                <Link to={SETTINGS_PATH} className={STANDALONE_LINK}>
                  {t("nav.settings")}
                </Link>
              </RequirePermission>
              <RequirePermission permission="manage_backups">
                <Link to={BACKUPS_PATH} className={STANDALONE_LINK}>
                  {t("nav.backups")}
                </Link>
              </RequirePermission>
            </nav>
          )}
          <div className="ms-auto flex flex-wrap items-center gap-x-4 gap-y-2">
            {status === "authenticated" && user !== null && (
              <>
                <CommandPalette />
                <NotificationBell />
                <p className="text-sm text-slate-700" data-testid="current-user">
                  {t("auth.signed_in_as", {
                    name: user.display_name,
                    roles: formatList(user.roles),
                  })}
                </p>
                <button
                  type="button"
                  className={SECONDARY_BUTTON}
                  onClick={() => void logout()}
                  disabled={loggingOut}
                >
                  {t("auth.sign_out")}
                </button>
              </>
            )}
            {status === "anonymous" && location.pathname !== LOGIN_PATH && (
              <Link
                to={loginPageUrl(location.pathname + location.search + location.hash)}
                className={STANDALONE_LINK}
              >
                {t("auth.sign_in")}
              </Link>
            )}
          </div>
        </div>
      </header>
      <MaintenanceNotice status={maintenance} />
      <main id={MAIN_CONTENT_ID} tabIndex={-1} className="mx-auto max-w-5xl px-4 py-6 outline-none">
        <Suspense fallback={null}>
          <Outlet />
        </Suspense>
      </main>
    </div>
  );
}
