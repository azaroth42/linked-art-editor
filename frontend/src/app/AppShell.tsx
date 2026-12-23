import { Suspense } from "react";
import { useTranslation } from "react-i18next";
import { Link, NavLink, Outlet, useLocation } from "react-router";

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
import { HEADER_BUTTON, NAV_ITEM } from "./styles.ts";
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
    <div className="min-h-screen bg-paper text-ink">
      <a
        href={`#${MAIN_CONTENT_ID}`}
        className="sr-only focus:not-sr-only focus:absolute focus:start-2 focus:top-2 focus:z-10 focus:rounded focus:bg-surface focus:px-3 focus:py-2 focus:text-accent"
      >
        {t("app.skip_to_main")}
      </a>
      <header className="bg-accent text-white [--focus-ring:var(--color-white)]">
        <div className="mx-auto flex max-w-[90rem] flex-wrap items-center gap-x-5 gap-y-2 px-4 py-2 sm:px-6">
          <Link
            to="/"
            className="inline-flex min-h-8 items-center font-serif text-2xl font-semibold tracking-tight text-white"
          >
            {t("app.title")}
          </Link>
          {status === "authenticated" && user !== null && (
            <nav aria-label={t("nav.label")} className="flex flex-wrap items-center gap-1">
              <NavLink to={SEARCH_PATH} className={NAV_ITEM}>
                {t("nav.search")}
              </NavLink>
              <RequirePermission permission="publish">
                <NavLink to={INBOX_PATH} className={NAV_ITEM}>
                  {t("nav.inbox")}
                </NavLink>
              </RequirePermission>
              <RequirePermission permission="publish">
                <NavLink to={IMPORT_PATH} className={NAV_ITEM}>
                  {t("nav.import")}
                </NavLink>
              </RequirePermission>
              <RequirePermission permission="manage_vocabularies">
                <NavLink to="/admin/vocab" className={NAV_ITEM}>
                  {t("nav.vocab_manager")}
                </NavLink>
              </RequirePermission>
              <RequirePermission permission="manage_system">
                <NavLink to="/admin/sidecars" className={NAV_ITEM}>
                  {t("nav.sidecars")}
                </NavLink>
                <NavLink to={HEALTH_PATH} className={NAV_ITEM}>
                  {t("nav.health")}
                </NavLink>
                <NavLink to={SETTINGS_PATH} className={NAV_ITEM}>
                  {t("nav.settings")}
                </NavLink>
              </RequirePermission>
              <RequirePermission permission="manage_backups">
                <NavLink to={BACKUPS_PATH} className={NAV_ITEM}>
                  {t("nav.backups")}
                </NavLink>
              </RequirePermission>
            </nav>
          )}
          <div className="ms-auto flex flex-wrap items-center gap-x-3 gap-y-2">
            {status === "authenticated" && user !== null && (
              <>
                <CommandPalette />
                <NotificationBell />
                <p
                  className="max-w-52 text-xs leading-tight break-words text-white"
                  data-testid="current-user"
                >
                  {t("auth.signed_in_as", {
                    name: user.display_name,
                    roles: formatList(user.roles),
                  })}
                </p>
                <button
                  type="button"
                  className={HEADER_BUTTON}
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
                className={HEADER_BUTTON}
              >
                {t("auth.sign_in")}
              </Link>
            )}
          </div>
        </div>
      </header>
      <MaintenanceNotice status={maintenance} />
      <main
        id={MAIN_CONTENT_ID}
        tabIndex={-1}
        className="mx-auto max-w-[90rem] px-4 pt-8 pb-16 outline-none sm:px-6"
      >
        <Suspense fallback={null}>
          <Outlet />
        </Suspense>
      </main>
    </div>
  );
}
