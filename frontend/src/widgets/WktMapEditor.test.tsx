import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { stubFetch } from "../api/testing.ts";
import { stubLocaleFetch } from "../i18n/testing.ts";
import { draft, projected, renderWidget, slot } from "./testing.tsx";
import type { Geometry } from "./wkt.ts";
import { WktMapEditor } from "./WktMapEditor.tsx";

/** MapLibre needs WebGL: the map is replaced by a button that "draws" a point. */
vi.mock("./WktMap.tsx", () => ({
  default: ({ onDraw }: { onDraw: (geometry: Geometry) => void }) => (
    // eslint-disable-next-line i18next/no-literal-string -- test control
    <button type="button" onClick={() => onDraw({ type: "Point", coordinates: [4.88, 52.36] })}>
      draw
    </button>
  ),
}));

const BOUNDARY = slot({
  id: "boundary",
  label: { en: "Boundary" },
  path: "defined_by",
  widget: "wkt",
  multiple: false,
});

const textArea = () => screen.getByLabelText<HTMLTextAreaElement>("Boundary as Well-Known Text");

beforeEach(stubLocaleFetch);
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("WktMapEditor", () => {
  it("normalizes typed WKT and stores it on blur", async () => {
    const user = userEvent.setup();
    const doc = draft();
    renderWidget(<WktMapEditor slot={BOUNDARY} base={null} />, doc);
    await screen.findByText("draw");
    await user.type(textArea(), "POLYGON((0 0, 0 1, 1 1, 1 0))");
    await user.tab();
    expect(projected(doc).defined_by).toBe("POLYGON((0 0, 1 0, 1 1, 0 1, 0 0))");
    expect(textArea().value).toBe("POLYGON((0 0, 1 0, 1 1, 0 1, 0 0))");
  });

  it("shows an error and writes nothing for text it cannot read", async () => {
    const user = userEvent.setup();
    const doc = draft({ defined_by: "POINT(1 2)" });
    renderWidget(<WktMapEditor slot={BOUNDARY} base={null} />, doc);
    await screen.findByText("draw");
    await user.clear(textArea());
    await user.type(textArea(), "POINT(200 0)");
    await user.keyboard("{Control>}{Enter}{/Control}");
    expect(screen.getByTestId("wkt-error").textContent).toContain("Longitudes");
    expect(textArea().getAttribute("aria-invalid")).toBe("true");
    expect(projected(doc).defined_by).toBe("POINT(1 2)");
  });

  it("replaces the value with a drawn geometry, and clears it", async () => {
    const user = userEvent.setup();
    const doc = draft({ defined_by: "POINT(1 2)" });
    renderWidget(<WktMapEditor slot={BOUNDARY} base={null} />, doc);
    await user.click(await screen.findByText("draw"));
    expect(projected(doc).defined_by).toBe("POINT(4.88 52.36)");
    await waitFor(() => expect(textArea().value).toBe("POINT(4.88 52.36)"));
    await user.click(screen.getByRole("button", { name: "Clear" }));
    expect(projected(doc)).not.toHaveProperty("defined_by");
  });

  it("reads a GeoJSON file", async () => {
    const doc = draft();
    renderWidget(<WktMapEditor slot={BOUNDARY} base={null} />, doc);
    await screen.findByText("draw");
    const file = new File(
      [JSON.stringify({ type: "Feature", geometry: { type: "Point", coordinates: [10, 20] } })],
      "place.geojson",
      { type: "application/geo+json" },
    );
    fireEvent.change(screen.getByTestId("wkt-geojson-file"), { target: { files: [file] } });
    await waitFor(() => expect(projected(doc).defined_by).toBe("POINT(10 20)"));
  });

  it("keeps a stored value it cannot read, and says so", async () => {
    const doc = draft({ defined_by: "LINESTRING(0 0, 1 1)" });
    renderWidget(<WktMapEditor slot={BOUNDARY} base={null} />, doc);
    expect(await screen.findByTestId("wkt-unreadable")).toBeTruthy();
    expect(textArea().value).toBe("LINESTRING(0 0, 1 1)");
    expect(projected(doc).defined_by).toBe("LINESTRING(0 0, 1 1)");
  });

  it("does not offer the gazetteer when no gazetteer dataset is loaded", async () => {
    const requests = stubFetch({
      "GET /api/search/gazetteer": () => Response.json({ available: false, results: [] }),
    });
    renderWidget(<WktMapEditor slot={BOUNDARY} base={null} />, draft());
    await screen.findByText("draw");
    await waitFor(() => expect(requests.length).toBe(1));
    expect(screen.queryByRole("button", { name: "Seed from gazetteer" })).toBeNull();
  });

  it("seeds the geometry from a gazetteer place, normalized", async () => {
    const user = userEvent.setup();
    stubFetch({
      "GET /api/search/gazetteer": (request) => {
        const q = new URL(request.url).searchParams.get("q");
        if (q === null) {
          return Response.json({ available: true, results: [] });
        }
        return Response.json({
          available: true,
          results: [
            {
              id: "https://sws.geonames.org/2759794",
              label: "Amsterdam",
              context: "North Holland",
              source: "geonames",
              wkt: "POINT(4.88969 52.37403)",
            },
          ],
        });
      },
    });
    const doc = draft();
    renderWidget(<WktMapEditor slot={BOUNDARY} base={null} />, doc);
    await user.click(await screen.findByRole("button", { name: "Seed from gazetteer" }));
    await user.type(screen.getByLabelText("Place name in the gazetteer"), "Amst");
    await user.click(
      await screen.findByRole("button", { name: "Use Amsterdam (North Holland, GeoNames)" }),
    );
    expect(projected(doc).defined_by).toBe("POINT(4.88969 52.37403)");
    expect(textArea().value).toBe("POINT(4.88969 52.37403)");
    expect(screen.queryByTestId("gazetteer-panel")).toBeNull();
  });
});
