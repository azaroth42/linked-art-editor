import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

// The design tokens (docs/design.md): the contrast of every pair in use, and no colour in the
// source but the tokens. Tailwind's stock palette is off, so a stock utility would silently do
// nothing.

const SRC = join(process.cwd(), "src");
const css = readFileSync(join(SRC, "index.css"), "utf8");
const tokens = new Map(
  [...css.matchAll(/--color-([a-z-]+):\s*(#[0-9a-f]{6})/g)].map((m) => [m[1] ?? "", m[2] ?? ""]),
);

function luminance(name: string): number {
  const hex = tokens.get(name);
  if (hex === undefined) {
    throw new Error(`No colour token ${name}`);
  }
  const [r = 0, g = 0, b = 0] = [1, 3, 5].map((at) => {
    const c = Number.parseInt(hex.slice(at, at + 2), 16) / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(a: string, b: string): number {
  const [light = 0, dark = 0] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (light + 0.05) / (dark + 0.05);
}

const STATUSES = ["success", "review", "warning", "danger"];
const SURFACES = ["paper", "surface", "sunken", "accent-tint", "accent-tint-strong"];

/** Text: at least 4.5:1 (WCAG 1.4.3). */
const TEXT: [string, string][] = [
  ...["ink", "ink-muted", "accent", "accent-hover"].flatMap((fg) =>
    SURFACES.map((bg): [string, string] => [fg, bg]),
  ),
  ...["paper", "surface", "accent-tint"].map((bg): [string, string] => ["ink-subtle", bg]),
  ["ink", "sunken-strong"],
  ...["accent", "accent-hover", "accent-strong"].map((bg): [string, string] => ["white", bg]),
  ...STATUSES.flatMap((status) =>
    [`${status}-tint`, "surface", "paper", "sunken"].map((bg): [string, string] => [status, bg]),
  ),
];

/** Borders of controls and statuses, and the focus ring: at least 3:1 (WCAG 1.4.11). */
const PARTS: [string, string][] = [
  ...SURFACES.slice(0, 3).map((bg): [string, string] => ["line-strong", bg]),
  ...SURFACES.map((bg): [string, string] => ["focus", bg]),
  ...STATUSES.flatMap((status): [string, string][] => [
    [`${status}-line`, `${status}-tint`],
    [`${status}-line`, "surface"],
  ]),
];

describe("the design tokens", () => {
  it.each(TEXT)("text in %s on %s has at least 4.5:1", (fg, bg) => {
    expect(contrast(fg, bg)).toBeGreaterThanOrEqual(4.5);
  });

  it.each(PARTS)("%s on %s has at least 3:1", (fg, bg) => {
    expect(contrast(fg, bg)).toBeGreaterThanOrEqual(3);
  });

  it("are the only colours the components use", () => {
    const stock =
      /[\w:-]*-(?:slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)-\d{2,3}\b/g;
    const found = readdirSync(SRC, { recursive: true, encoding: "utf8" })
      .filter((file) => /\.tsx?$/.test(file) && !/\.test\.|^spikes/.test(file))
      .flatMap((file) =>
        [...readFileSync(join(SRC, file), "utf8").matchAll(stock)].map((m) => `${file}: ${m[0]}`),
      );
    expect(found).toEqual([]);
  });
});
