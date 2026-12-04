import { type DragEvent, lazy, Suspense, useId, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { removeValue, setScalar } from "../crdt/paths.ts";
import { useSlotText, useValue, useWidgetEnv, type WidgetProps } from "./environment.ts";
import { SlotFieldset } from "./SlotFieldset.tsx";
import { ERROR, FIELD, HELP, LABEL, SMALL_BUTTON, TEXTAREA } from "./styles.ts";
import { useBoundText } from "./useBoundText.ts";
import {
  fromGeoJson,
  type Geometry,
  normalizeWkt,
  parseWkt,
  toWkt,
  type WktProblem,
} from "./wkt.ts";

/** MapLibre GL JS and Terra Draw load only when a map is shown. */
const WktMap = lazy(() => import("./WktMap.tsx"));

/**
 * Whether "Seed from gazetteer" is offered: it copies a place's geometry from the TGN or
 * GeoNames sidecar datasets, which arrive with Step 2.14. Until they do it is not offered.
 * TODO(Step 2.14): search the sidecars here; docs/questions.md, "Step 2.12", item 3.
 */
export function gazetteerAvailable(): boolean {
  return false;
}

const GEOJSON_TYPES = new Set(["application/geo+json", "application/json", ""]);

/**
 * `wkt`: `Place.defined_by`, a `geo:wktLiteral` (Step 2.12). A map (MapLibre GL JS with Terra
 * Draw) draws a point, a bounding box or a polygon; the raw WKT text area and a `.geojson` file
 * (dropped on the slot, or chosen with "Load a GeoJSON file") are the accessible equivalents and
 * the only way to enter holes. Whatever the source, the geometry is normalized (`wkt.ts`:
 * longitude/latitude, closed rings, counter-clockwise outer rings) and stored as the slot's one
 * last-writer-wins value; text that does not parse is shown as an error and not written. A value
 * the widget cannot read stays as it is (and in the text area) until it is replaced.
 */
export function WktMapEditor({ slot, base }: WidgetProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const { label, help } = useSlotText(slot);
  const value = useValue(env.doc, slot.path, base);
  const stored = typeof value === "string" ? value : "";
  const textId = useId();
  const textHelpId = useId();
  const errorId = useId();
  const field = useRef<HTMLTextAreaElement>(null);
  const file = useRef<HTMLInputElement>(null);
  const [problem, setProblem] = useState<WktProblem | null>(null);
  const [showMap, setShowMap] = useState(true);
  useBoundText(field, stored);
  const geometry = useMemo<Geometry | null>(() => {
    const parsed = parseWkt(stored);
    return parsed.ok ? parsed.geometry : null;
  }, [stored]);

  const write = (wkt: string | null) => {
    setProblem(null);
    if (wkt === null) {
      removeValue(env.doc, slot.path, { base, origin: env.origin });
    } else if (wkt !== stored) {
      setScalar(env.doc, slot.path, wkt, { base, origin: env.origin });
    }
  };
  const applyText = () => {
    const text = field.current?.value ?? "";
    if (text.trim() === "") {
      write(null);
      return;
    }
    const normalized = normalizeWkt(text);
    if (normalized.ok) {
      write(normalized.wkt);
      if (field.current !== null) {
        field.current.value = normalized.wkt;
      }
    } else {
      setProblem(normalized.problem);
    }
  };
  const readGeoJson = async (source: File) => {
    try {
      const parsed = fromGeoJson(JSON.parse(await source.text()));
      if (parsed.ok) {
        write(toWkt(parsed.geometry));
      } else {
        setProblem(parsed.problem);
      }
    } catch {
      setProblem("geojson");
    }
  };
  const onDragOver = (event: DragEvent<HTMLElement>) => {
    if (!env.disabled && Array.from(event.dataTransfer.types).includes("Files")) {
      event.preventDefault();
      event.dataTransfer.dropEffect = "copy";
    }
  };
  const onDrop = (event: DragEvent<HTMLElement>) => {
    const dropped = event.dataTransfer.files[0];
    if (env.disabled || dropped === undefined) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    if (dropped.name.toLowerCase().endsWith(".geojson") || GEOJSON_TYPES.has(dropped.type)) {
      void readGeoJson(dropped);
    } else {
      setProblem("geojson");
    }
  };

  return (
    <div onDragOver={onDragOver} onDrop={onDrop} data-testid="wkt-editor">
      <SlotFieldset label={label} help={help} required={slot.required}>
        <div>
          <button
            type="button"
            className={SMALL_BUTTON}
            aria-pressed={showMap}
            onClick={() => setShowMap((shown) => !shown)}
          >
            {t("wkt.show_map")}
          </button>
        </div>
        {showMap && (
          <Suspense fallback={<p className={HELP}>{t("wkt.map_loading")}</p>}>
            <WktMap
              geometry={geometry}
              label={label}
              disabled={env.disabled}
              onDraw={(drawn) => write(toWkt(drawn))}
            />
          </Suspense>
        )}
        <div className={FIELD}>
          <label htmlFor={textId} className={LABEL}>
            {t("wkt.text", { label })}
          </label>
          <textarea
            id={textId}
            ref={field}
            rows={3}
            spellCheck={false}
            className={`${TEXTAREA} font-mono`}
            defaultValue={stored}
            disabled={env.disabled}
            aria-describedby={problem === null ? textHelpId : `${textHelpId} ${errorId}`}
            aria-invalid={problem === null ? undefined : true}
            onBlur={applyText}
            onKeyDown={(event) => {
              if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
                event.preventDefault();
                applyText();
              }
            }}
          />
          <p id={textHelpId} className={HELP}>
            {t("wkt.text_help")}
          </p>
          {problem !== null && (
            <p id={errorId} className={ERROR} data-testid="wkt-error">
              {t(`wkt.error.${problem}`)}
            </p>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            className={SMALL_BUTTON}
            disabled={env.disabled}
            onClick={applyText}
          >
            {t("wkt.apply")}
          </button>
          <button
            type="button"
            className={SMALL_BUTTON}
            disabled={env.disabled || stored === ""}
            onClick={() => {
              write(null);
              if (field.current !== null) {
                field.current.value = "";
              }
            }}
          >
            {t("wkt.clear")}
          </button>
          <button
            type="button"
            className={SMALL_BUTTON}
            disabled={env.disabled}
            onClick={() => file.current?.click()}
          >
            {t("wkt.load_geojson")}
          </button>
          <input
            ref={file}
            type="file"
            accept=".geojson,application/geo+json,application/json"
            hidden
            aria-label={t("wkt.load_geojson")}
            data-testid="wkt-geojson-file"
            disabled={env.disabled}
            onChange={(event) => {
              const chosen = event.target.files?.[0];
              if (chosen !== undefined) {
                void readGeoJson(chosen);
              }
              event.target.value = "";
            }}
          />
          {gazetteerAvailable() && (
            <button type="button" className={SMALL_BUTTON} disabled>
              {t("wkt.seed_gazetteer")}
            </button>
          )}
        </div>
        {stored !== "" && geometry === null && (
          <p className={HELP} data-testid="wkt-unreadable">
            {t("wkt.unreadable")}
          </p>
        )}
      </SlotFieldset>
    </div>
  );
}
