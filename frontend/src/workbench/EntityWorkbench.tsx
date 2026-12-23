import { type KeyboardEvent, useEffect, useId, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { useSearch } from "../api/hooks/search.ts";
import { CARD, SECONDARY_BUTTON } from "../app/styles.ts";
import { FIELD, HELP, INPUT, LABEL } from "../widgets/styles.ts";
import type { WorkbenchEntity } from "./refPayload.ts";
import { usePinned, useWorkbenchList, useWorkbenchOpen } from "./workbenchStore.ts";
import { WorkbenchItem } from "./WorkbenchItem.tsx";

/** The tabs, in order. */
const TABS = ["search", "recent", "pinned"] as const;
type Tab = (typeof TABS)[number];
const [SEARCH, RECENT, PINNED] = TABS;

/** Wait this long after the last keystroke before searching (milliseconds). */
const SEARCH_DEBOUNCE = 250;

/** A list of workbench items, or a line saying it is empty. */
function ItemList({
  items,
  list,
  empty,
  userId,
}: {
  items: readonly WorkbenchEntity[];
  list: Tab;
  empty: string;
  userId: string;
}) {
  const { pinned, pin, unpin } = usePinned(userId);
  if (items.length === 0) {
    return <p className={HELP}>{empty}</p>;
  }
  return (
    <ul className="flex flex-col gap-2">
      {items.map((entity) => (
        <WorkbenchItem
          key={entity.id}
          entity={entity}
          list={list}
          pinned={pinned.has(entity.id)}
          onTogglePin={() => (pinned.has(entity.id) ? unpin(entity.id) : pin(entity))}
        />
      ))}
    </ul>
  );
}

/** The Search tab: published records matching the typed words (`GET /api/search`, Step 2.7). */
function SearchTab({ userId }: { userId: string }) {
  const { t } = useTranslation("editor");
  const inputId = useId();
  const statusId = useId();
  const [query, setQuery] = useState("");
  const [debounced, setDebounced] = useState("");
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(query.trim()), SEARCH_DEBOUNCE);
    return () => clearTimeout(timer);
  }, [query]);
  const search = useSearch({ q: debounced }, { enabled: debounced !== "" });
  const items = useMemo<WorkbenchEntity[]>(
    () =>
      (search.data?.results ?? []).map((hit) => ({
        id: hit.uri,
        type: hit.type,
        _label: hit.label,
        recordId: hit.id,
      })),
    [search.data],
  );
  let status = "";
  if (debounced === "") {
    status = t("workbench.search_hint");
  } else if (search.isError) {
    status = t("workbench.search_failed");
  } else if (search.isFetching || debounced !== query.trim()) {
    status = t("workbench.searching");
  } else if (items.length === 0) {
    status = t("workbench.no_results");
  }
  return (
    <div className="flex flex-col gap-3">
      <div className={FIELD}>
        <label htmlFor={inputId} className={LABEL}>
          {t("workbench.search_label")}
        </label>
        <input
          id={inputId}
          type="search"
          className={INPUT}
          value={query}
          aria-describedby={statusId}
          onChange={(event) => setQuery(event.target.value)}
        />
        <p id={statusId} className={HELP}>
          {status}
        </p>
      </div>
      {debounced !== "" && items.length > 0 && (
        <ItemList items={items} list={SEARCH} empty="" userId={userId} />
      )}
    </div>
  );
}

/** The Recent tab: records lately opened in the editor, newest first. */
function RecentTab({ userId }: { userId: string }) {
  const { t } = useTranslation("editor");
  const { items } = useWorkbenchList("recent", userId);
  return (
    <ItemList items={items} list={RECENT} empty={t("workbench.recent_empty")} userId={userId} />
  );
}

/** The Pinned tab: the pinned tray, in the order things were pinned. */
function PinnedTab({ userId }: { userId: string }) {
  const { t } = useTranslation("editor");
  const { items } = usePinned(userId);
  return (
    <ItemList items={items} list={PINNED} empty={t("workbench.pinned_empty")} userId={userId} />
  );
}

/**
 * The Entity Workbench (Step 2.11, spec §6.4): a collapsible panel beside the editing form with
 * three tabs: Search (published records), Recent (records lately opened in the editor) and
 * Pinned (a tray of recurring entities). Pinned and Recent are kept in `localStorage` for the
 * signed-in user (`workbenchStore.ts`), and so is whether the panel is open. Every item can be
 * dragged onto a slot of the open record or linked to one with "Link to slot…"
 * (`WorkbenchItem`). The tabs follow the ARIA tabs pattern: arrows, Home and End move between
 * them and select the one they move to.
 */
export function EntityWorkbench({ userId }: { userId: string }) {
  const { t } = useTranslation("editor");
  const ids = useId();
  const [open, setOpen] = useWorkbenchOpen(userId);
  const [tab, setTab] = useState<Tab>("pinned");
  const tabs = useRef<(HTMLButtonElement | null)[]>([]);
  const panelId = `${ids}-panel`;
  const tabId = (name: Tab) => `${ids}-tab-${name}`;

  const onTabKeyDown = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    let next: number;
    if (event.key === "ArrowRight" || event.key === "ArrowDown") {
      next = (index + 1) % TABS.length;
    } else if (event.key === "ArrowLeft" || event.key === "ArrowUp") {
      next = (index - 1 + TABS.length) % TABS.length;
    } else if (event.key === "Home") {
      next = 0;
    } else if (event.key === "End") {
      next = TABS.length - 1;
    } else {
      return;
    }
    event.preventDefault();
    setTab(TABS[next] ?? "pinned");
    tabs.current[next]?.focus();
  };

  return (
    <section
      aria-labelledby={`${ids}-heading`}
      className={`flex flex-col gap-3 lg:sticky lg:top-4 ${open ? "w-full lg:w-80" : ""}`}
      data-testid="entity-workbench"
    >
      <h2 id={`${ids}-heading`} className="sr-only">
        {t("workbench.title")}
      </h2>
      <div>
        <button
          type="button"
          className={SECONDARY_BUTTON}
          aria-expanded={open}
          aria-controls={`${ids}-body`}
          onClick={() => setOpen(!open)}
        >
          {t(open ? "workbench.hide" : "workbench.show")}
        </button>
      </div>
      <div id={`${ids}-body`} hidden={!open} className={`${CARD} flex flex-col gap-3`}>
        {open && (
          <>
            <div
              role="tablist"
              aria-label={t("workbench.title")}
              className="flex gap-1 border-b border-line"
            >
              {TABS.map((name, index) => (
                <button
                  key={name}
                  ref={(element) => {
                    tabs.current[index] = element;
                  }}
                  id={tabId(name)}
                  type="button"
                  role="tab"
                  aria-selected={tab === name}
                  aria-controls={panelId}
                  tabIndex={tab === name ? 0 : -1}
                  className={`-mb-px min-h-6 border-b-3 px-3 py-1.5 text-sm font-medium ${
                    tab === name
                      ? "border-accent text-accent"
                      : "border-transparent text-ink-muted hover:text-ink"
                  }`}
                  onClick={() => setTab(name)}
                  onKeyDown={(event) => onTabKeyDown(event, index)}
                >
                  {t(`workbench.tab_${name}`)}
                </button>
              ))}
            </div>
            <div id={panelId} role="tabpanel" aria-labelledby={tabId(tab)}>
              {tab === "search" && <SearchTab userId={userId} />}
              {tab === "recent" && <RecentTab userId={userId} />}
              {tab === "pinned" && <PinnedTab userId={userId} />}
            </div>
          </>
        )}
      </div>
    </section>
  );
}
