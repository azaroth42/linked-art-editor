import "maplibre-gl/dist/maplibre-gl.css";

import {
  type GeoJSONSource,
  Map as MapLibreMap,
  NavigationControl,
  type StyleSpecification,
} from "maplibre-gl";
import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  TerraDraw,
  TerraDrawPointMode,
  TerraDrawPolygonMode,
  TerraDrawRectangleMode,
} from "terra-draw";
import { TerraDrawMapLibreGLAdapter } from "terra-draw-maplibre-gl-adapter";

import { ERROR, HELP, SMALL_BUTTON } from "./styles.ts";
import { fromGeoJson, type Geometry } from "./wkt.ts";

interface WktMapProps {
  /** The stored geometry, or `null` (none, or one the widget cannot read). */
  geometry: Geometry | null;
  /** The slot's label (the map's accessible name). */
  label: string;
  disabled: boolean;
  /** A geometry was drawn (already normalized). */
  onDraw: (geometry: Geometry) => void;
}

type DrawMode = "point" | "rectangle" | "polygon";
const MODES: DrawMode[] = ["point", "rectangle", "polygon"];
const SHAPE = "stored-geometry";
const GRATICULE = "graticule";

/**
 * A blank map with a 30° graticule: no tile server is configured yet (docs/questions.md, "Step
 * 2.12"), so the editor sends no request for a base map.
 */
const STYLE: StyleSpecification = {
  version: 8,
  sources: {},
  layers: [{ id: "background", type: "background", paint: { "background-color": "#eef2f6" } }],
};

function graticule(): GeoJSON.FeatureCollection {
  const features: GeoJSON.Feature[] = [];
  for (let lon = -180; lon <= 180; lon += 30) {
    features.push({
      type: "Feature",
      properties: {},
      geometry: {
        type: "LineString",
        coordinates: [
          [lon, -85],
          [lon, 85],
        ],
      },
    });
  }
  for (let lat = -60; lat <= 60; lat += 30) {
    features.push({
      type: "Feature",
      properties: {},
      geometry: {
        type: "LineString",
        coordinates: [
          [-180, lat],
          [180, lat],
        ],
      },
    });
  }
  return { type: "FeatureCollection", features };
}

function shapeData(geometry: Geometry | null): GeoJSON.FeatureCollection {
  return {
    type: "FeatureCollection",
    features: geometry === null ? [] : [{ type: "Feature", properties: {}, geometry }],
  };
}

function bounds(geometry: Geometry): [[number, number], [number, number]] {
  const points =
    geometry.type === "Point"
      ? [geometry.coordinates]
      : geometry.type === "Polygon"
        ? geometry.coordinates.flat()
        : geometry.coordinates.flat(2);
  const lons = points.map(([lon]) => lon);
  const lats = points.map(([, lat]) => lat);
  return [
    [Math.min(...lons), Math.min(...lats)],
    [Math.max(...lons), Math.max(...lats)],
  ];
}

/**
 * The map of `WktMapEditor` (Step 2.12): MapLibre GL JS shows the stored geometry, and Terra Draw
 * draws a new one (a point, a rectangle, a polygon), which replaces it. Terra Draw never edits
 * the stored geometry, so holes entered as text are never lost. Drawing needs a pointer; the
 * text area and the GeoJSON file are the keyboard equivalents. If the browser cannot run WebGL
 * the map says so and the text area still works.
 */
export default function WktMap({ geometry, label, disabled, onDraw }: WktMapProps) {
  const { t } = useTranslation("editor");
  const container = useRef<HTMLDivElement>(null);
  const map = useRef<MapLibreMap | null>(null);
  const draw = useRef<TerraDraw | null>(null);
  const onDrawRef = useRef(onDraw);
  onDrawRef.current = onDraw;
  const [ready, setReady] = useState(false);
  const [failed, setFailed] = useState(false);
  const [mode, setMode] = useState<DrawMode | null>(null);
  const helpId = useId();

  useEffect(() => {
    const element = container.current;
    if (element === null) {
      return undefined;
    }
    let created: MapLibreMap;
    try {
      created = new MapLibreMap({
        container: element,
        style: STYLE,
        center: [0, 20],
        zoom: 0.5,
        attributionControl: false,
        renderWorldCopies: false,
      });
    } catch {
      setFailed(true);
      return undefined;
    }
    map.current = created;
    created.addControl(new NavigationControl({ showCompass: false }));
    created.on("load", () => {
      created.addSource(GRATICULE, { type: "geojson", data: graticule() });
      created.addLayer({
        id: GRATICULE,
        type: "line",
        source: GRATICULE,
        paint: { "line-color": "#94a3b8", "line-width": 0.5 },
      });
      created.addSource(SHAPE, { type: "geojson", data: shapeData(null) });
      created.addLayer({
        id: `${SHAPE}-fill`,
        type: "fill",
        source: SHAPE,
        filter: ["==", "$type", "Polygon"],
        paint: { "fill-color": "#1d4ed8", "fill-opacity": 0.2 },
      });
      created.addLayer({
        id: `${SHAPE}-line`,
        type: "line",
        source: SHAPE,
        filter: ["==", "$type", "Polygon"],
        paint: { "line-color": "#1d4ed8", "line-width": 2 },
      });
      created.addLayer({
        id: `${SHAPE}-point`,
        type: "circle",
        source: SHAPE,
        filter: ["==", "$type", "Point"],
        paint: { "circle-color": "#1d4ed8", "circle-radius": 6 },
      });
      const terra = new TerraDraw({
        adapter: new TerraDrawMapLibreGLAdapter({ map: created }),
        modes: [new TerraDrawPointMode(), new TerraDrawRectangleMode(), new TerraDrawPolygonMode()],
      });
      terra.start();
      terra.on("finish", (id) => {
        const feature = terra.getSnapshotFeature(id);
        terra.clear();
        terra.setMode("static");
        setMode(null);
        const parsed = feature === undefined ? null : fromGeoJson(feature.geometry);
        if (parsed?.ok === true) {
          onDrawRef.current(parsed.geometry);
        }
      });
      draw.current = terra;
      setReady(true);
    });
    created.on("error", () => undefined);
    return () => {
      draw.current?.stop();
      draw.current = null;
      created.remove();
      map.current = null;
      setReady(false);
    };
  }, []);

  useEffect(() => {
    const current = map.current;
    if (!ready || current === null) {
      return;
    }
    (current.getSource(SHAPE) as GeoJSONSource | undefined)?.setData(shapeData(geometry));
    if (geometry !== null) {
      current.fitBounds(bounds(geometry), { padding: 40, maxZoom: 10, animate: false });
    }
  }, [ready, geometry]);

  const choose = (next: DrawMode) => {
    const terra = draw.current;
    if (terra === null) {
      return;
    }
    const active = mode === next ? null : next;
    terra.setMode(active ?? "static");
    setMode(active);
  };

  return (
    <div className="flex flex-col gap-2">
      {failed ? (
        <p className={ERROR}>{t("wkt.map_failed")}</p>
      ) : (
        <div
          ref={container}
          className="h-72 w-full overflow-hidden rounded border border-slate-300"
          role="group"
          aria-label={t("wkt.map_label", { label })}
          aria-describedby={helpId}
          data-testid="wkt-map"
        />
      )}
      {!failed && (
        <div className="flex flex-wrap gap-2" role="group" aria-label={t("wkt.draw_tools")}>
          {MODES.map((name) => (
            <button
              key={name}
              type="button"
              className={SMALL_BUTTON}
              aria-pressed={mode === name}
              disabled={disabled || !ready}
              onClick={() => choose(name)}
            >
              {t(`wkt.draw.${name}`)}
            </button>
          ))}
        </div>
      )}
      <p id={helpId} className={HELP}>
        {t("wkt.map_help")}
      </p>
    </div>
  );
}
