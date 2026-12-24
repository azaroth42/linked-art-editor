import { useEffect, useId } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { type BacklinkItem, useBacklinks } from "../api/hooks/curation.ts";
import { DisclosureIcon } from "../app/DisclosureIcon.tsx";
import { SECONDARY_BUTTON, STANDALONE_LINK, TOOL_PART, TOOL_PART_HEADING } from "../app/styles.ts";
import { useErrorMessage } from "../app/useErrorMessage.ts";
import { ERROR, HELP } from "../widgets/styles.ts";
import { editorFocusPath, editorPath } from "./links.ts";

interface BacklinksPanelProps {
  recordId: string;
  expanded: boolean;
  onToggle: (expanded: boolean) => void;
  /** Changing it reloads an open panel (after the server refused a delete). */
  reloadKey: number;
}

/**
 * "What refers to this record" (Step 2.5; spec §6.5, Interactive Backlinks). A collapsible panel
 * grouped by predicate with counts of referring records (`GET /api/records/{id}/backlinks`, read
 * from QLever, so a few moments behind the latest publishes). Each item links to the referring
 * record's editor; "Unlink in …" opens that editor in a new tab at the field that holds the
 * reference (`?focus=<JSON Pointer>`), where the user removes it and publishes.
 */
export function BacklinksPanel({ recordId, expanded, onToggle, reloadKey }: BacklinksPanelProps) {
  const { t } = useTranslation(["editor", "errors"]);
  const errorMessage = useErrorMessage();
  const headingId = useId();
  const bodyId = useId();
  const backlinks = useBacklinks(recordId, expanded);
  const { refetch } = backlinks;

  useEffect(() => {
    if (expanded && reloadKey > 0) {
      void refetch();
    }
  }, [expanded, reloadKey, refetch]);

  const data = backlinks.data;
  return (
    <section aria-labelledby={headingId} className={TOOL_PART} data-testid="backlinks">
      <h3 id={headingId} className={TOOL_PART_HEADING}>
        <button
          type="button"
          className="inline-flex min-h-6 min-w-6 items-center gap-2 rounded-control text-start hover:text-accent"
          aria-expanded={expanded}
          aria-controls={bodyId}
          onClick={() => onToggle(!expanded)}
        >
          <DisclosureIcon open={expanded} />
          {t("backlinks.title")}
          {expanded && data !== undefined && (
            <span className="font-normal text-ink-muted">
              {t("backlinks.count", { count: data.total })}
            </span>
          )}
        </button>
      </h3>
      <div id={bodyId} hidden={!expanded} className="mt-2 flex flex-col gap-3">
        {expanded && (
          <>
            <p className={HELP}>{t("backlinks.lag")}</p>
            {backlinks.isFetching && data === undefined && <p>{t("backlinks.loading")}</p>}
            {backlinks.isError && (
              <div className="flex flex-wrap items-center gap-2">
                <p className={ERROR}>{errorMessage(backlinks.error) ?? t("backlinks.failed")}</p>
                <button
                  type="button"
                  className={SECONDARY_BUTTON}
                  onClick={() => void backlinks.refetch()}
                >
                  {t("backlinks.reload")}
                </button>
              </div>
            )}
            {data !== undefined && data.total === 0 && <p>{t("backlinks.none")}</p>}
            {data?.predicates.map((group) => (
              <div key={group.predicate} className="flex flex-col gap-1">
                <h4 className="font-semibold text-ink" title={group.predicate}>
                  {t("backlinks.predicate", {
                    term: group.term ?? group.predicate,
                    count: group.count,
                  })}
                </h4>
                <ul className="flex flex-col gap-1 ps-4">
                  {group.items.map((item) => (
                    <BacklinkEntry key={item.uri} item={item} />
                  ))}
                </ul>
                {group.count > group.items.length && (
                  <p className={HELP}>
                    {t("backlinks.more", { count: group.count - group.items.length })}
                  </p>
                )}
              </div>
            ))}
          </>
        )}
      </div>
    </section>
  );
}

function BacklinkEntry({ item }: { item: BacklinkItem }) {
  const { t } = useTranslation("editor");
  const label = item.label ?? item.uri;
  return (
    <li className="flex flex-wrap items-center gap-x-3">
      {item.id === null ? (
        <a href={item.uri} className={STANDALONE_LINK}>
          {label}
        </a>
      ) : (
        <Link to={editorPath(item.id)} className={STANDALONE_LINK}>
          {label}
        </Link>
      )}
      {item.type !== null && <span className="text-sm text-ink-muted">{item.type}</span>}
      {item.id !== null && item.path !== null && (
        <a
          href={editorFocusPath(item.id, item.path)}
          target="_blank"
          rel="noopener noreferrer"
          className={STANDALONE_LINK}
          title={t("backlinks.unlink_hint")}
        >
          {t("backlinks.unlink", { label })}
        </a>
      )}
    </li>
  );
}
