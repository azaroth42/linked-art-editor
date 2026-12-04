import { lazy, Suspense, useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { addNode, type YMap } from "../crdt/paths.ts";
import type { JsonObject } from "../crdt/rules.ts";
import { useYPath } from "../crdt/useYPath.ts";
import { useEditorDrop } from "../editor/dropContext.ts";
import { useWidgetEnv } from "./environment.ts";
import { iiifSourceOf, regionRepresentation, type ViewerFragment } from "./iiifSource.ts";
import { HELP, SMALL_BUTTON } from "./styles.ts";

/** Canvas Panel costs about 175 kB gzip: its wrapper loads when a viewer is first opened. */
const IIIFViewer = lazy(() =>
  import("./IIIFViewer.tsx").then((module) => ({ default: module.IIIFViewer })),
);

interface IiifPreviewProps {
  /** The embedded `VisualItem` or `LinguisticObject`. */
  base: YMap;
  /** `digitally_shown_by` or `digitally_carried_by`. */
  carrier: string;
  /** The accessible name of the entry, e.g. "Images 1". */
  name: string;
}

/**
 * "Show in IIIF viewer" for a `digital_object` entry whose digital object is a IIIF Manifest or
 * image service (`iiifSourceOf`), and the viewer (`IIIFViewer`) once opened. A region or time
 * segment taken in the viewer is added as a new `representation` of the record, as one undoable
 * edit.
 */
export function IiifPreview({ base, carrier, name }: IiifPreviewProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const drop = useEditorDrop();
  const viewerId = useId();
  const [open, setOpen] = useState(false);
  const { json } = useYPath(env.doc, `${carrier}[DigitalObject]`, { base });
  const source = json.map(iiifSourceOf).find((found) => found !== null) ?? null;
  if (source === null) {
    return null;
  }
  const addFragment = (fragment: ViewerFragment) => {
    addNode(env.doc, "representation", regionRepresentation(fragment) as JsonObject, {
      origin: env.origin,
    });
    drop?.announce(t("iiif.added", { target: fragment.target }));
  };
  return (
    <div className="flex flex-col gap-2">
      <div>
        <button
          type="button"
          className={SMALL_BUTTON}
          aria-expanded={open}
          aria-controls={viewerId}
          onClick={() => setOpen((value) => !value)}
        >
          {t(open ? "iiif.hide" : "iiif.show", { name })}
        </button>
      </div>
      <div id={viewerId} hidden={!open}>
        {open && (
          <Suspense fallback={<p className={HELP}>{t("iiif.loading")}</p>}>
            <IIIFViewer
              manifestId={source.manifestId}
              imageService={source.imageService}
              name={name}
              onAddFragment={env.disabled ? null : addFragment}
            />
          </Suspense>
        )}
      </div>
    </div>
  );
}
