/**
 * Well-Known Text for `Place.defined_by` (`geo:wktLiteral`, Step 2.12): parse, normalize, write.
 *
 * Supported geometries: `POINT`, `POLYGON` (with holes; a bounding box is a five-point polygon)
 * and `MULTIPOLYGON`, two-dimensional. Normalized form, written by `WktMapEditor` as the one
 * last-writer-wins value of the slot:
 *
 * - coordinates in longitude/latitude order (CRS84, the default of `geo:wktLiteral`). A literal
 *   that names EPSG:4326 (`<http://www.opengis.net/def/crs/EPSG/0/4326> POINT(lat lon)`) has its
 *   axes swapped and the CRS dropped; `SRID=4326;` (EWKT, lon/lat) is dropped;
 * - every ring closed, the outer ring of each polygon counter-clockwise and its holes clockwise
 *   (the winding order RFC 7946 asks for);
 * - longitudes within [-180, 180] and latitudes within [-90, 90], else an error;
 * - `POINT(lon lat)`, `POLYGON((…), (…))`, numbers as JavaScript prints them, without exponents.
 *
 * GeoJSON (a geometry, a Feature, or a FeatureCollection with one feature) is read the same way.
 */

export type Position = [number, number];

export type Geometry =
  | { type: "Point"; coordinates: Position }
  | { type: "Polygon"; coordinates: Position[][] }
  | { type: "MultiPolygon"; coordinates: Position[][][] };

/** Why a text or file is no geometry the widget can write (an i18n key under `wkt.error`). */
export type WktProblem =
  "syntax" | "unsupported" | "dimensions" | "range" | "ring" | "crs" | "geojson" | "empty";

export type Parsed = { ok: true; geometry: Geometry } | { ok: false; problem: WktProblem };

const CRS84 = new Set([
  "http://www.opengis.net/def/crs/OGC/1.3/CRS84",
  "http://www.opengis.net/def/crs/OGC/1.3/CRS84/",
]);
const EPSG_4326 = /^https?:\/\/www\.opengis\.net\/def\/crs\/EPSG\/0\/4326\/?$/;
const WKT_START =
  /^\s*(?:SRID=\d+;\s*)?(?:<[^>]*>\s*)?(?:POINT|POLYGON|MULTIPOLYGON|LINESTRING|MULTIPOINT|MULTILINESTRING|GEOMETRYCOLLECTION)\b/i;

/** Whether `text` starts like WKT (for Smart Paste); it may still fail to parse. */
export function looksLikeWkt(text: string): boolean {
  return WKT_START.test(text);
}

function failure(problem: WktProblem): Parsed {
  return { ok: false, problem };
}

class Problem extends Error {
  constructor(readonly problem: WktProblem) {
    super(problem);
  }
}

/** A nested list of numbers: `(1 2, 3 4)` → `[[1, 2], [3, 4]]`, `((…))` → deeper. */
type Nested = number[] | Nested[];

/** `MULTIPOLYGON(((…)))` nests three deep; anything deeper is no geometry read here. */
const MAX_DEPTH = 3;
/** One position, `1 2` (or more numbers), matched at `lastIndex` (sticky, so never re-sliced). */
const NUMBERS =
  /[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?(?:\s+[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)*/y;

function parseNested(text: string): Nested {
  let index = 0;
  const skip = () => {
    while (index < text.length && /\s/.test(text[index] ?? "")) {
      index += 1;
    }
  };
  const list = (depth: number): Nested => {
    skip();
    // A stored value is parsed while rendering: `POLYGON((((((…` must not overflow the stack.
    if (text[index] !== "(" || depth > MAX_DEPTH) {
      throw new Problem("syntax");
    }
    index += 1;
    skip();
    const items: Nested[] = [];
    const numbers: number[][] = [];
    if (text[index] === "(") {
      for (;;) {
        items.push(list(depth + 1));
        skip();
        if (text[index] === ",") {
          index += 1;
          continue;
        }
        break;
      }
    } else {
      for (;;) {
        skip();
        NUMBERS.lastIndex = index;
        const match = NUMBERS.exec(text);
        if (match === null) {
          throw new Problem("syntax");
        }
        index += match[0].length;
        numbers.push(match[0].trim().split(/\s+/).map(Number));
        skip();
        if (text[index] === ",") {
          index += 1;
          continue;
        }
        break;
      }
    }
    skip();
    if (text[index] !== ")") {
      throw new Problem("syntax");
    }
    index += 1;
    return items.length > 0 ? items : (numbers as unknown as Nested);
  };
  const result = list(1);
  skip();
  if (index !== text.length) {
    throw new Problem("syntax");
  }
  return result;
}

function position(value: unknown, swap: boolean): Position {
  if (!Array.isArray(value) || !value.every((n) => typeof n === "number" && Number.isFinite(n))) {
    throw new Problem("syntax");
  }
  if (value.length !== 2) {
    throw new Problem(value.length > 2 ? "dimensions" : "syntax");
  }
  const [first, second] = value as [number, number];
  return swap ? [second, first] : [first, second];
}

function positions(value: unknown, swap: boolean): Position[] {
  if (!Array.isArray(value)) {
    throw new Problem("syntax");
  }
  return value.map((item) => position(item, swap));
}

function rings(value: unknown, swap: boolean): Position[][] {
  if (!Array.isArray(value) || value.length === 0) {
    throw new Problem("syntax");
  }
  return value.map((ring) => positions(ring, swap));
}

/** Twice the signed area of a ring in lon/lat (positive: counter-clockwise). */
export function signedArea(ring: Position[]): number {
  let sum = 0;
  for (let i = 0; i < ring.length - 1; i += 1) {
    const [x1, y1] = ring[i] as Position;
    const [x2, y2] = ring[i + 1] as Position;
    sum += x1 * y2 - x2 * y1;
  }
  return sum;
}

function checkRange([lon, lat]: Position): void {
  if (lon < -180 || lon > 180 || lat < -90 || lat > 90) {
    throw new Problem("range");
  }
}

function normalizeRing(ring: Position[], outer: boolean): Position[] {
  if (ring.length === 0) {
    throw new Problem("ring");
  }
  const first = ring[0] as Position;
  const last = ring[ring.length - 1] as Position;
  const closed = first[0] === last[0] && first[1] === last[1] ? [...ring] : [...ring, first];
  if (closed.length < 4) {
    throw new Problem("ring");
  }
  closed.forEach(checkRange);
  const area = signedArea(closed);
  if (area === 0) {
    throw new Problem("ring");
  }
  return (outer ? area < 0 : area > 0) ? closed.reverse() : closed;
}

function normalizePolygon(polygon: Position[][]): Position[][] {
  return polygon.map((ring, index) => normalizeRing(ring, index === 0));
}

/** Close rings, orient them (outer counter-clockwise, holes clockwise), check the ranges. */
export function normalize(geometry: Geometry): Geometry {
  switch (geometry.type) {
    case "Point":
      checkRange(geometry.coordinates);
      return { type: "Point", coordinates: [...geometry.coordinates] };
    case "Polygon":
      return { type: "Polygon", coordinates: normalizePolygon(geometry.coordinates) };
    case "MultiPolygon":
      return { type: "MultiPolygon", coordinates: geometry.coordinates.map(normalizePolygon) };
  }
}

function run(fn: () => Geometry): Parsed {
  try {
    return { ok: true, geometry: normalize(fn()) };
  } catch (error) {
    if (error instanceof Problem) {
      return failure(error.problem);
    }
    throw error;
  }
}

/** Parse a WKT literal (optionally with a CRS IRI or `SRID=`) and normalize it. */
export function parseWkt(input: string): Parsed {
  let text = input.trim();
  if (text === "") {
    return failure("empty");
  }
  let swap = false;
  const srid = /^SRID=(\d+);\s*/i.exec(text);
  if (srid !== null) {
    if (srid[1] !== "4326") {
      return failure("crs");
    }
    text = text.slice(srid[0].length);
  }
  const crs = /^<([^>]*)>\s*/.exec(text);
  if (crs !== null) {
    const iri = crs[1] ?? "";
    if (EPSG_4326.test(iri)) {
      swap = true;
    } else if (!CRS84.has(iri)) {
      return failure("crs");
    }
    text = text.slice(crs[0].length);
  }
  const head = /^([A-Za-z]+)\s*(?:(Z|M|ZM)\s*)?/i.exec(text);
  if (head === null) {
    return failure("syntax");
  }
  if (head[2] !== undefined) {
    return failure("dimensions");
  }
  const kind = (head[1] ?? "").toUpperCase();
  const body = text.slice(head[0].length);
  if (/^EMPTY$/i.test(body.trim())) {
    return failure("empty");
  }
  return run(() => {
    switch (kind) {
      case "POINT": {
        const nested = parseNested(body);
        const only = positions(nested, swap);
        if (only.length !== 1) {
          throw new Problem("syntax");
        }
        return { type: "Point", coordinates: only[0] as Position };
      }
      case "POLYGON":
        return { type: "Polygon", coordinates: rings(parseNested(body), swap) };
      case "MULTIPOLYGON": {
        const nested = parseNested(body);
        if (!Array.isArray(nested) || nested.length === 0) {
          throw new Problem("syntax");
        }
        return { type: "MultiPolygon", coordinates: nested.map((polygon) => rings(polygon, swap)) };
      }
      default:
        throw new Problem("unsupported");
    }
  });
}

function number(value: number): string {
  const text = String(value);
  if (!/e/i.test(text)) {
    return text;
  }
  return value.toFixed(12).replace(/\.?0+$/, "");
}

function list(items: Position[]): string {
  return items.map(([lon, lat]) => `${number(lon)} ${number(lat)}`).join(", ");
}

function polygonText(polygon: Position[][]): string {
  return `(${polygon.map((ring) => `(${list(ring)})`).join(", ")})`;
}

/** The WKT of a (normalized) geometry. */
export function toWkt(geometry: Geometry): string {
  switch (geometry.type) {
    case "Point":
      return `POINT(${list([geometry.coordinates])})`;
    case "Polygon":
      return `POLYGON${polygonText(geometry.coordinates)}`;
    case "MultiPolygon":
      return `MULTIPOLYGON(${geometry.coordinates.map(polygonText).join(", ")})`;
  }
}

/** Parse and normalize, then write: the value the widget stores, or the problem. */
export function normalizeWkt(
  input: string,
): { ok: true; wkt: string } | { ok: false; problem: WktProblem } {
  const parsed = parseWkt(input);
  return parsed.ok ? { ok: true, wkt: toWkt(parsed.geometry) } : parsed;
}

/** A GeoJSON geometry, Feature or one-feature FeatureCollection as a normalized geometry. */
export function fromGeoJson(value: unknown): Parsed {
  let geometry: unknown = value;
  if (typeof geometry === "object" && geometry !== null) {
    const object = geometry as Record<string, unknown>;
    if (object.type === "FeatureCollection") {
      const features = Array.isArray(object.features) ? object.features : [];
      if (features.length !== 1) {
        return failure("geojson");
      }
      geometry = (features[0] as Record<string, unknown> | undefined)?.geometry;
    } else if (object.type === "Feature") {
      geometry = object.geometry;
    }
  }
  if (typeof geometry !== "object" || geometry === null) {
    return failure("geojson");
  }
  const { type, coordinates } = geometry as { type?: unknown; coordinates?: unknown };
  return run(() => {
    switch (type) {
      case "Point":
        return { type: "Point", coordinates: position(coordinates, false) };
      case "Polygon":
        return { type: "Polygon", coordinates: rings(coordinates, false) };
      case "MultiPolygon":
        if (!Array.isArray(coordinates) || coordinates.length === 0) {
          throw new Problem("geojson");
        }
        return {
          type: "MultiPolygon",
          coordinates: coordinates.map((polygon) => rings(polygon, false)),
        };
      default:
        throw new Problem("unsupported");
    }
  });
}

/** A bounding box (west, south, east, north) as a counter-clockwise polygon. */
export function boundingBox(west: number, south: number, east: number, north: number): Geometry {
  return normalize({
    type: "Polygon",
    coordinates: [
      [
        [west, south],
        [east, south],
        [east, north],
        [west, north],
        [west, south],
      ],
    ],
  });
}

/** The corners `[[west, south], [east, north]]` of a geometry (what the map zooms to). */
export function bounds(geometry: Geometry): [Position, Position] {
  const points =
    geometry.type === "Point"
      ? [geometry.coordinates]
      : geometry.type === "Polygon"
        ? geometry.coordinates.flat()
        : geometry.coordinates.flat(2);
  // Not `Math.min(...lons)`: a boundary of 150,000 points overflows the argument stack.
  let [west, south, east, north] = [Infinity, Infinity, -Infinity, -Infinity];
  for (const [lon, lat] of points) {
    west = Math.min(west, lon);
    south = Math.min(south, lat);
    east = Math.max(east, lon);
    north = Math.max(north, lat);
  }
  return [
    [west, south],
    [east, north],
  ];
}
