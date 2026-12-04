import { describe, expect, it } from "vitest";

import {
  boundingBox,
  bounds,
  fromGeoJson,
  looksLikeWkt,
  normalizeWkt,
  parseWkt,
  signedArea,
  toWkt,
} from "./wkt.ts";

const ok = (input: string) => {
  const result = normalizeWkt(input);
  if (!result.ok) {
    throw new Error(`expected ${input} to parse, got ${result.problem}`);
  }
  return result.wkt;
};
const problem = (input: string) => {
  const result = normalizeWkt(input);
  return result.ok ? null : result.problem;
};

describe("looksLikeWkt", () => {
  it("recognizes WKT, EWKT and CRS-prefixed literals, and nothing else", () => {
    expect(looksLikeWkt("POINT(1 2)")).toBe(true);
    expect(looksLikeWkt("  polygon ((0 0, 1 0, 1 1, 0 0))")).toBe(true);
    expect(looksLikeWkt("SRID=4326;POINT(1 2)")).toBe(true);
    expect(looksLikeWkt("<http://www.opengis.net/def/crs/OGC/1.3/CRS84> POINT(1 2)")).toBe(true);
    expect(looksLikeWkt("LINESTRING(0 0, 1 1)")).toBe(true);
    expect(looksLikeWkt("Pointless remarks")).toBe(false);
    expect(looksLikeWkt("https://example.org/")).toBe(false);
  });
});

describe("normalizeWkt", () => {
  it("writes a point in longitude/latitude order", () => {
    expect(ok("point ( 4.88   52.36 )")).toBe("POINT(4.88 52.36)");
    expect(ok("SRID=4326;POINT(4.88 52.36)")).toBe("POINT(4.88 52.36)");
    expect(ok("<http://www.opengis.net/def/crs/OGC/1.3/CRS84> POINT(4.88 52.36)")).toBe(
      "POINT(4.88 52.36)",
    );
  });

  it("swaps the axes of an EPSG:4326 literal and drops the CRS", () => {
    expect(ok("<http://www.opengis.net/def/crs/EPSG/0/4326> POINT(52.36 4.88)")).toBe(
      "POINT(4.88 52.36)",
    );
  });

  it("closes rings and turns a clockwise outer ring counter-clockwise", () => {
    // Clockwise and unclosed.
    expect(ok("POLYGON((0 0, 0 1, 1 1, 1 0))")).toBe("POLYGON((0 0, 1 0, 1 1, 0 1, 0 0))");
    // Already counter-clockwise: unchanged.
    expect(ok("POLYGON((0 0, 1 0, 1 1, 0 1, 0 0))")).toBe("POLYGON((0 0, 1 0, 1 1, 0 1, 0 0))");
  });

  it("keeps holes and turns them clockwise", () => {
    const wkt = ok("POLYGON((0 0, 10 0, 10 10, 0 10, 0 0), (2 2, 4 2, 4 4, 2 4, 2 2))");
    expect(wkt).toBe("POLYGON((0 0, 10 0, 10 10, 0 10, 0 0), (2 2, 2 4, 4 4, 4 2, 2 2))");
    const parsed = parseWkt(wkt);
    expect(parsed.ok && parsed.geometry.type === "Polygon").toBe(true);
    if (parsed.ok && parsed.geometry.type === "Polygon") {
      const [outer, hole] = parsed.geometry.coordinates;
      expect(signedArea(outer ?? [])).toBeGreaterThan(0);
      expect(signedArea(hole ?? [])).toBeLessThan(0);
    }
  });

  it("normalizes each polygon of a multipolygon", () => {
    expect(ok("MULTIPOLYGON(((0 0, 0 1, 1 1, 1 0, 0 0)), ((5 5, 6 5, 6 6, 5 5)))")).toBe(
      "MULTIPOLYGON(((0 0, 1 0, 1 1, 0 1, 0 0)), ((5 5, 6 5, 6 6, 5 5)))",
    );
  });

  it("writes numbers without exponents", () => {
    expect(ok("POINT(1e-7 2.5E1)")).toBe("POINT(0.0000001 25)");
  });

  it("names what is wrong with text it cannot store", () => {
    expect(problem("")).toBe("empty");
    expect(problem("POINT EMPTY")).toBe("empty");
    expect(problem("POINT(1)")).toBe("syntax");
    expect(problem("POINT(1 2")).toBe("syntax");
    expect(problem("POINT(1 2) trailing")).toBe("syntax");
    expect(problem("POINT(1 2 3)")).toBe("dimensions");
    expect(problem("POINT Z (1 2 3)")).toBe("dimensions");
    expect(problem("LINESTRING(0 0, 1 1)")).toBe("unsupported");
    expect(problem("POINT(181 0)")).toBe("range");
    expect(problem("POINT(0 -91)")).toBe("range");
    expect(problem("POLYGON((0 0, 1 1, 0 0))")).toBe("ring");
    expect(problem("POLYGON((0 0, 1 1, 2 2, 0 0))")).toBe("ring"); // no area
    expect(problem("SRID=3857;POINT(1 2)")).toBe("crs");
    expect(problem("<http://www.opengis.net/def/crs/EPSG/0/3857> POINT(1 2)")).toBe("crs");
  });
});

describe("fromGeoJson", () => {
  const square = [
    [
      [0, 0],
      [0, 1],
      [1, 1],
      [1, 0],
      [0, 0],
    ],
  ];

  it("reads a geometry, a feature and a one-feature collection", () => {
    const expected = "POLYGON((0 0, 1 0, 1 1, 0 1, 0 0))";
    const geometry = { type: "Polygon", coordinates: square };
    for (const value of [
      geometry,
      { type: "Feature", properties: {}, geometry },
      { type: "FeatureCollection", features: [{ type: "Feature", properties: {}, geometry }] },
    ]) {
      const parsed = fromGeoJson(value);
      expect(parsed.ok && toWkt(parsed.geometry)).toBe(expected);
    }
    const point = fromGeoJson({ type: "Point", coordinates: [4.88, 52.36] });
    expect(point.ok && toWkt(point.geometry)).toBe("POINT(4.88 52.36)");
  });

  it("refuses collections of several features, other types and junk", () => {
    const feature = { type: "Feature", geometry: { type: "Point", coordinates: [0, 0] } };
    expect(fromGeoJson({ type: "FeatureCollection", features: [feature, feature] })).toEqual({
      ok: false,
      problem: "geojson",
    });
    expect(fromGeoJson({ type: "LineString", coordinates: [[0, 0]] })).toEqual({
      ok: false,
      problem: "unsupported",
    });
    expect(fromGeoJson("POINT(1 2)")).toEqual({ ok: false, problem: "geojson" });
    expect(fromGeoJson({ type: "Point", coordinates: [0, 0, 5] })).toEqual({
      ok: false,
      problem: "dimensions",
    });
  });
});

describe("boundingBox", () => {
  it("is a closed counter-clockwise polygon", () => {
    expect(toWkt(boundingBox(-1, -2, 3, 4))).toBe("POLYGON((-1 -2, 3 -2, 3 4, -1 4, -1 -2))");
  });
});

describe("review of Step 2.12: large and hostile values", () => {
  it("refuses parentheses nested deeper than a MULTIPOLYGON instead of overflowing the stack", () => {
    const deep = `POLYGON${"(".repeat(200_000)}`;
    expect(parseWkt(deep)).toEqual({ ok: false, problem: "syntax" });
    expect(parseWkt("POLYGON((((0 0, 1 0, 1 1, 0 0))))")).toEqual({ ok: false, problem: "syntax" });
    expect(parseWkt("MULTIPOLYGON(((0 0, 1 0, 1 1, 0 0)))").ok).toBe(true);
  });

  it("reads and bounds a boundary of 200,000 points", () => {
    const count = 200_000;
    const ring: string[] = [];
    for (let i = 0; i < count; i += 1) {
      const angle = (2 * Math.PI * i) / count;
      ring.push(`${(100 * Math.cos(angle)).toFixed(6)} ${(50 * Math.sin(angle)).toFixed(6)}`);
    }
    const started = performance.now();
    const parsed = parseWkt(`POLYGON((${ring.join(", ")}))`);
    expect(performance.now() - started).toBeLessThan(5000);
    expect(parsed.ok).toBe(true);
    if (parsed.ok) {
      expect(bounds(parsed.geometry)).toEqual([
        [-100, -50],
        [100, 50],
      ]);
    }
  });

  it("bounds a point and a multipolygon", () => {
    expect(bounds({ type: "Point", coordinates: [4, 52] })).toEqual([
      [4, 52],
      [4, 52],
    ]);
    const parsed = parseWkt("MULTIPOLYGON(((0 0, 1 0, 1 1, 0 0)), ((5 5, 9 5, 9 7, 5 5)))");
    expect(parsed.ok && bounds(parsed.geometry)).toEqual([
      [0, 0],
      [9, 7],
    ]);
  });
});
