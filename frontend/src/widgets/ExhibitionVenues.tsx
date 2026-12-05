import { useId, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate } from "react-router";

import { useBacklinks } from "../api/hooks/curation.ts";
import { useCreateRecordWith } from "../api/hooks/editing.ts";
import { STANDALONE_LINK } from "../app/styles.ts";
import { useErrorMessage } from "../app/useErrorMessage.ts";
import { editorPath } from "../editor/links.ts";
import { useYPath } from "../crdt/useYPath.ts";
import { referencesAt } from "./edits.ts";
import { useWidgetEnv } from "./environment.ts";
import { CONCEPT_PATH, localRecordId, VENUE_TERM, venueFor } from "./exhibition.ts";
import { ERROR, HELP, SMALL_BUTTON } from "./styles.ts";

interface ExhibitionVenuesProps {
  /** The URI of the exhibition being edited, which the new venue is part of. */
  recordUri: string;
  /** Its name, which the new venue starts with. */
  title: string;
}

/**
 * The venues of an exhibition at several venues (issue #208): each venue is an exhibition record
 * of its own that is `part_of` this one (linked.art Exhibitions, "Multiple Venues").
 *
 * "Show venues" lists the published records whose `part_of` is this exhibition, read-only, from
 * the backlinks (`GET /api/records/{id}/backlinks`, the `part_of` group; a few moments behind the
 * latest publishes), each linking to its editor. "Add venue" creates a venue (`POST /api/records`
 * with a template: named like the exhibition, typed Exhibition, `part_of` it, influenced by the
 * same concepts) and opens it, where its place, dates, organizer and objects are filled in.
 * Nothing is written into this exhibition.
 */
export function ExhibitionVenues({ recordUri, title }: ExhibitionVenuesProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const errorMessage = useErrorMessage();
  const navigate = useNavigate();
  const headingId = useId();
  const bodyId = useId();
  const [expanded, setExpanded] = useState(false);
  const recordId = localRecordId(recordUri, recordUri);
  const backlinks = useBacklinks(recordId ?? "", expanded && recordId !== null);
  const create = useCreateRecordWith();
  const { json: conceptJson } = useYPath(env.doc, CONCEPT_PATH, { base: null });
  const concepts = useMemo(
    () =>
      conceptJson.length === 0
        ? []
        : referencesAt(env.doc, CONCEPT_PATH, null).map(({ reference }) => ({
            id: reference.id,
            label: reference.label ?? env.refLabels.get(reference.id) ?? null,
          })),
    [env.doc, env.refLabels, conceptJson],
  );
  const venues = useMemo(() => {
    const groups = backlinks.data?.predicates.filter((group) => group.term === VENUE_TERM) ?? [];
    return {
      items: groups.flatMap((group) => group.items),
      more: groups.reduce((sum, group) => sum + Math.max(0, group.count - group.items.length), 0),
    };
  }, [backlinks.data]);

  const onAdd = () => {
    create.mutate(
      {
        type: "Activity",
        template: venueFor({ id: recordUri, label: title === "" ? null : title }, title, concepts),
      },
      { onSuccess: (created) => void navigate(editorPath(created.id)) },
    );
  };

  return (
    <div role="group" aria-labelledby={headingId} className="flex flex-col items-start gap-2">
      <p id={headingId} className="font-semibold text-slate-900">
        {t("widgets.exhibition.venues")}
      </p>
      <p className={HELP}>{t("widgets.exhibition.venues_help")}</p>
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          className={SMALL_BUTTON}
          aria-expanded={expanded}
          aria-controls={bodyId}
          disabled={recordId === null}
          onClick={() => setExpanded(!expanded)}
        >
          {expanded ? t("widgets.exhibition.hide_venues") : t("widgets.exhibition.show_venues")}
        </button>
        <button
          type="button"
          className={SMALL_BUTTON}
          disabled={env.disabled || create.isPending || recordId === null}
          onClick={onAdd}
        >
          {t("widgets.exhibition.add_venue")}
        </button>
      </div>
      {create.isError && (
        <p className={ERROR} role="alert">
          {errorMessage(create.error) ?? t("widgets.exhibition.create_failed")}
        </p>
      )}
      <div id={bodyId} hidden={!expanded} className="flex flex-col gap-1">
        {expanded && (
          <>
            <p className={HELP}>{t("widgets.exhibition.venues_lag")}</p>
            {backlinks.isFetching && backlinks.data === undefined && (
              <p>{t("widgets.exhibition.venues_loading")}</p>
            )}
            {backlinks.isError && (
              <p className={ERROR}>
                {errorMessage(backlinks.error) ?? t("widgets.exhibition.venues_failed")}
              </p>
            )}
            {backlinks.data !== undefined && venues.items.length === 0 && (
              <p>{t("widgets.exhibition.venues_none")}</p>
            )}
            {venues.items.length > 0 && (
              <ul className="flex flex-col gap-1 ps-4">
                {venues.items.map((item) => (
                  <li key={item.uri}>
                    {item.id === null ? (
                      <a href={item.uri} className={STANDALONE_LINK}>
                        {item.label ?? item.uri}
                      </a>
                    ) : (
                      <Link to={editorPath(item.id)} className={STANDALONE_LINK}>
                        {item.label ?? item.uri}
                      </Link>
                    )}
                  </li>
                ))}
              </ul>
            )}
            {venues.more > 0 && (
              <p className={HELP}>{t("backlinks.more", { count: venues.more })}</p>
            )}
          </>
        )}
      </div>
    </div>
  );
}
