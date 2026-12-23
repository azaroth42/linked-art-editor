import { useId } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate } from "react-router";

import { type BacklinkItem, type BacklinkPredicate, useBacklinks } from "../api/hooks/curation.ts";
import { useCreateRecordWith } from "../api/hooks/editing.ts";
import { DisclosureIcon } from "../app/DisclosureIcon.tsx";
import { CARD, PANEL_HEADING, SECONDARY_BUTTON, STANDALONE_LINK } from "../app/styles.ts";
import { useErrorMessage } from "../app/useErrorMessage.ts";
import { provenanceEventFor } from "../widgets/provenance.ts";
import { ERROR, HELP } from "../widgets/styles.ts";
import { editorPath } from "./links.ts";

/**
 * The properties through which a provenance event's parts refer to an object: an acquisition
 * transfers its ownership, a transfer of custody its custody (linked.art provenance pages).
 */
export const PROVENANCE_TERMS: readonly string[] = [
  "transferred_title_of",
  "transferred_custody_of",
];

/** A provenance event that refers to the object, and how. */
export interface ProvenanceEntry {
  item: BacklinkItem;
  /** The properties through which it refers to the object (`PROVENANCE_TERMS`). */
  terms: string[];
}

/** The referring records of the backlink groups of `PROVENANCE_TERMS`, each once, in order. */
export function provenanceEntries(predicates: readonly BacklinkPredicate[]): {
  entries: ProvenanceEntry[];
  more: number;
} {
  const byUri = new Map<string, ProvenanceEntry>();
  let more = 0;
  for (const term of PROVENANCE_TERMS) {
    for (const group of predicates) {
      if (group.term !== term) {
        continue;
      }
      more += Math.max(0, group.count - group.items.length);
      for (const item of group.items) {
        const entry = byUri.get(item.uri);
        if (entry === undefined) {
          byUri.set(item.uri, { item, terms: [term] });
        } else if (!entry.terms.includes(term)) {
          entry.terms.push(term);
        }
      }
    }
  }
  return { entries: [...byUri.values()], more };
}

interface ObjectProvenancePanelProps {
  recordId: string;
  /** The object's URI, which a new provenance event's acquisition refers to. */
  recordUri: string;
  /** The object's label, written on that reference; `null` without one. */
  label: string | null;
  expanded: boolean;
  onToggle: (expanded: boolean) => void;
  /** May create records (`edit_draft`). */
  mayEdit: boolean;
}

/**
 * The provenance of an object (issue #209), in the editor of a `HumanMadeObject`: the published
 * provenance events whose acquisitions or transfers of custody refer to it, read-only, from the
 * backlinks (`GET /api/records/{id}/backlinks`, the groups `transferred_title_of` and
 * `transferred_custody_of`, so a few moments behind the latest publishes), each linking to its
 * editor. "New provenance event for this object" creates a provenance event whose one
 * acquisition transfers this object (`POST /api/records` with a template) and opens it. The
 * event is a record of its own: nothing is written into the object.
 */
export function ObjectProvenancePanel({
  recordId,
  recordUri,
  label,
  expanded,
  onToggle,
  mayEdit,
}: ObjectProvenancePanelProps) {
  const { t } = useTranslation(["editor", "errors"]);
  const errorMessage = useErrorMessage();
  const navigate = useNavigate();
  const headingId = useId();
  const bodyId = useId();
  const backlinks = useBacklinks(recordId, expanded);
  const create = useCreateRecordWith();
  const found = backlinks.data === undefined ? null : provenanceEntries(backlinks.data.predicates);

  const onCreate = () => {
    create.mutate(
      { type: "Activity", template: provenanceEventFor({ id: recordUri, label }) },
      { onSuccess: (created) => void navigate(editorPath(created.id)) },
    );
  };

  return (
    <section
      aria-labelledby={headingId}
      className={`${CARD} w-full`}
      data-testid="object-provenance"
    >
      <h2 id={headingId} className={PANEL_HEADING}>
        <button
          type="button"
          className="inline-flex min-h-6 min-w-6 items-center gap-2 rounded-control text-start hover:text-accent"
          aria-expanded={expanded}
          aria-controls={bodyId}
          onClick={() => onToggle(!expanded)}
        >
          <DisclosureIcon open={expanded} />
          {t("object_provenance.title")}
        </button>
      </h2>
      {mayEdit && (
        <div className="mt-2 flex flex-col items-start gap-1">
          <button
            type="button"
            className={SECONDARY_BUTTON}
            disabled={create.isPending || recordUri === ""}
            onClick={onCreate}
          >
            {t("object_provenance.new_event")}
          </button>
          {create.isError && (
            <p className={ERROR} role="alert">
              {errorMessage(create.error) ?? t("object_provenance.create_failed")}
            </p>
          )}
        </div>
      )}
      <div id={bodyId} hidden={!expanded} className="mt-2 flex flex-col gap-2">
        {expanded && (
          <>
            <p className={HELP}>{t("object_provenance.lag")}</p>
            {backlinks.isFetching && found === null && <p>{t("object_provenance.loading")}</p>}
            {backlinks.isError && (
              <div className="flex flex-wrap items-center gap-2">
                <p className={ERROR}>
                  {errorMessage(backlinks.error) ?? t("object_provenance.failed")}
                </p>
                <button
                  type="button"
                  className={SECONDARY_BUTTON}
                  onClick={() => void backlinks.refetch()}
                >
                  {t("backlinks.reload")}
                </button>
              </div>
            )}
            {found !== null && found.entries.length === 0 && <p>{t("object_provenance.none")}</p>}
            {found !== null && found.entries.length > 0 && (
              <ul className="flex flex-col gap-1 ps-4">
                {found.entries.map(({ item, terms }) => (
                  <li key={item.uri} className="flex flex-wrap items-center gap-x-3">
                    {item.id === null ? (
                      <a href={item.uri} className={STANDALONE_LINK}>
                        {item.label ?? item.uri}
                      </a>
                    ) : (
                      <Link to={editorPath(item.id)} className={STANDALONE_LINK}>
                        {item.label ?? item.uri}
                      </Link>
                    )}
                    <span className={HELP}>
                      {terms.map((term) => t(`object_provenance.terms.${term}`)).join(", ")}
                    </span>
                  </li>
                ))}
              </ul>
            )}
            {found !== null && found.more > 0 && (
              <p className={HELP}>{t("backlinks.more", { count: found.more })}</p>
            )}
          </>
        )}
      </div>
    </section>
  );
}
