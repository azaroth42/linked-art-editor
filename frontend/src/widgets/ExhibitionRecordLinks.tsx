import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { STANDALONE_LINK } from "../app/styles.ts";
import { editorPath } from "../editor/links.ts";
import { GRID_PATH } from "../grid/gridParams.ts";
import { useYPath } from "../crdt/useYPath.ts";
import { referencesAt } from "./edits.ts";
import { useWidgetEnv } from "./environment.ts";
import { localRecordId } from "./exhibition.ts";

interface ExhibitionRecordLinksProps {
  /** The references to link to, from the record root. */
  path: string;
  /** The URI of the record being edited, which tells local records from others. */
  recordUri: string;
  /** Also link to the members of each set in the Grid. */
  grid: boolean;
}

/**
 * Links from an exhibition to the records it refers to at `path` that are records of this
 * installation: "Open <name>" (its editor) and, for sets, "Objects in <name>" (the Grid of its
 * members, `/grid?set=<id>`). References to records elsewhere get no link.
 */
export function ExhibitionRecordLinks({ path, recordUri, grid }: ExhibitionRecordLinksProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const { json } = useYPath(env.doc, path, { base: null });
  const local = useMemo(
    () =>
      json.length === 0
        ? []
        : referencesAt(env.doc, path, null).flatMap(({ reference }) => {
            const id = localRecordId(reference.id, recordUri);
            const label = reference.label ?? env.refLabels.get(reference.id) ?? reference.id;
            return id === null ? [] : [{ id, uri: reference.id, label }];
          }),
    [env.doc, env.refLabels, path, recordUri, json],
  );
  if (local.length === 0) {
    return null;
  }
  return (
    <ul className="flex flex-col gap-1 ps-4">
      {local.map(({ id, uri, label }) => (
        <li key={uri} className="flex flex-wrap items-center gap-x-3">
          <Link to={editorPath(id)} className={STANDALONE_LINK}>
            {t("widgets.exhibition.open", { label })}
          </Link>
          {grid && (
            <Link
              to={`${GRID_PATH}?${new URLSearchParams({ set: id }).toString()}`}
              className={STANDALONE_LINK}
            >
              {t("widgets.exhibition.open_grid", { label })}
            </Link>
          )}
        </li>
      ))}
    </ul>
  );
}
