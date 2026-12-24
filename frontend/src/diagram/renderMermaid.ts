/**
 * Drawing Mermaid text as an SVG element (Step 2.13).
 *
 * `mermaid` is loaded with a dynamic `import()` the first time a diagram is drawn, so it is a
 * separate chunk and never part of the editor's main bundle. It is configured once:
 *
 * - `securityLevel: "strict"`: Mermaid sanitizes labels and ignores `click` directives (the text
 *   from `toMermaid` has none anyway; clicks are wired here, to the editor's own handler).
 * - `htmlLabels: false`: labels are SVG `<text>`, never HTML in a `<foreignObject>`.
 * - `useMaxWidth: false`: the diagram keeps its natural size and its frame scrolls.
 * - `suppressErrorRendering: true`: a failure is a rejected promise, never an error drawing
 *   added to the page.
 * - `themeCSS`: the label of an arrow stands on an opaque box ({@link EDGE_LABEL_CSS}).
 *
 * Mermaid keeps global state while it draws, so drawings run one at a time.
 */
import type { MermaidConfig } from "mermaid";

/**
 * The background of the drawing: the `surface` token (`index.css`), written out because a
 * downloaded SVG has no stylesheet but its own.
 */
export const DIAGRAM_SURFACE = "#fffefb";
/** The text of an arrow's label: the `ink` token. */
export const DIAGRAM_INK = "#231f1a";

/**
 * An arrow's label interrupts its line: Mermaid's own box is half transparent, so the line shows
 * through the words. The stroke, in the same colour, is the box's padding.
 */
export const EDGE_LABEL_CSS = `
.edgeLabel rect.background { opacity: 1; fill: ${DIAGRAM_SURFACE}; stroke: ${DIAGRAM_SURFACE}; stroke-width: 6px; stroke-linejoin: round; }
.edgeLabel text { fill: ${DIAGRAM_INK}; }
`;

export const MERMAID_CONFIG: MermaidConfig = {
  startOnLoad: false,
  securityLevel: "strict",
  htmlLabels: false,
  maxTextSize: 200_000,
  suppressErrorRendering: true,
  flowchart: { htmlLabels: false, useMaxWidth: false, wrappingWidth: 400 },
  theme: "default",
  themeCSS: EDGE_LABEL_CSS,
};

type Mermaid = (typeof import("mermaid"))["default"];

let loading: Promise<Mermaid> | null = null;
let queue: Promise<unknown> = Promise.resolve();
let counter = 0;

/** Mermaid, loaded and configured on first use. */
export function loadMermaid(): Promise<Mermaid> {
  loading ??= import("mermaid").then(({ default: mermaid }) => {
    mermaid.initialize(MERMAID_CONFIG);
    return mermaid;
  });
  return loading;
}

/** What to put into the drawn SVG for assistive technology and downloads. */
export interface SvgText {
  title: string;
  description: string;
}

/** The alias (`n1`, `more`) of a drawn Mermaid node from its element id. */
export function aliasOfNodeId(id: string): string | null {
  return /-flowchart-([A-Za-z0-9]+)-\d+$/.exec(id)?.[1] ?? null;
}

/**
 * Draw `text` and return the SVG element, not yet in the document: `role="img"`, named by its
 * `<title>` and described by its `<desc>` (both set as text, never parsed), each drawn node
 * marked with `data-diagram-node="<alias>"`.
 */
export function renderMermaid(
  text: string,
  { title, description }: SvgText,
): Promise<SVGSVGElement> {
  const run = queue.then(async () => {
    const mermaid = await loadMermaid();
    counter += 1;
    const id = `lae-diagram-${String(counter)}`;
    const { svg } = await mermaid.render(id, text);
    const parsed = new DOMParser().parseFromString(svg, "image/svg+xml");
    const root = parsed.documentElement;
    if (!(root instanceof SVGSVGElement) || parsed.querySelector("parsererror") !== null) {
      throw new Error("mermaid returned no SVG");
    }
    const element = document.importNode(root, true);
    const titleElement = document.createElementNS("http://www.w3.org/2000/svg", "title");
    titleElement.id = `${id}-title`;
    titleElement.textContent = title;
    const descElement = document.createElementNS("http://www.w3.org/2000/svg", "desc");
    descElement.id = `${id}-desc`;
    descElement.textContent = description;
    for (const old of element.querySelectorAll(":scope > title, :scope > desc")) {
      old.remove();
    }
    element.prepend(titleElement, descElement);
    element.setAttribute("role", "img");
    element.removeAttribute("aria-roledescription");
    element.setAttribute("aria-labelledby", titleElement.id);
    element.setAttribute("aria-describedby", descElement.id);
    for (const node of element.querySelectorAll<SVGGElement>("g.node")) {
      const alias = aliasOfNodeId(node.id);
      if (alias !== null) {
        node.dataset.diagramNode = alias;
      }
    }
    return element;
  });
  queue = run.catch(() => undefined);
  return run;
}

/** The SVG as a standalone file (with its `<title>` and `<desc>`). */
export function svgFile(svg: SVGSVGElement): Blob {
  const copy = svg.cloneNode(true) as SVGSVGElement;
  copy.setAttribute("xmlns", "http://www.w3.org/2000/svg");
  const text = new XMLSerializer().serializeToString(copy);
  return new Blob([`<?xml version="1.0" encoding="UTF-8"?>\n${text}`], {
    type: "image/svg+xml",
  });
}
