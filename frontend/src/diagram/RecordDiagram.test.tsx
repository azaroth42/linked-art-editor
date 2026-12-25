import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { stubLocaleFetch } from "../i18n/testing.ts";
import { addNode, setScalar } from "../crdt/paths.ts";
import { project } from "../crdt/project.ts";
import { PROFILE } from "../editor/validation/testing.ts";
import { draft, renderWidget } from "../widgets/testing.tsx";
import { DIAGRAM_DELAY, RecordDiagram } from "./RecordDiagram.tsx";
import type { SvgText } from "./renderMermaid.ts";
import { type EquivalentsOf, knownFrom, NOTHING_KNOWN } from "../vocab/concepts.ts";

const ID = "0192f0c1-7b1e-7c3a-9d2e-5a1b2c3d4e5f";
const LANGUAGE = "en";
const SVG_NS = "http://www.w3.org/2000/svg";

/** Mermaid is not drawn in jsdom (no layout): a stand-in draws one `<g>` per node line. */
const render = vi.fn((text: string, { title, description }: SvgText) => {
  const svg = document.createElementNS(SVG_NS, "svg");
  const titleElement = document.createElementNS(SVG_NS, "title");
  titleElement.textContent = title;
  const descElement = document.createElementNS(SVG_NS, "desc");
  descElement.textContent = description;
  svg.append(titleElement, descElement);
  for (const match of text.matchAll(/^ {2}(n\d+)[[(]"/gm)) {
    const group = document.createElementNS(SVG_NS, "g");
    group.setAttribute("class", "node");
    group.dataset.diagramNode = match[1];
    svg.append(group);
  }
  return Promise.resolve(svg);
});

vi.mock("./renderMermaid.ts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./renderMermaid.ts")>()),
  renderMermaid: (text: string, svgText: SvgText) => render(text, svgText),
}));

beforeEach(() => {
  stubLocaleFetch();
  render.mockClear();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function renderDiagram(doc = draft({ identified_by: [{ type: "Name", content: "A vase" }] })) {
  const onJump = vi.fn();
  renderWidget(
    <RecordDiagram
      recordId={ID}
      doc={doc}
      labelLanguage={LANGUAGE}
      known={NOTHING_KNOWN}
      ready
      profile={PROFILE}
      onJump={onJump}
    />,
    doc,
  );
  return { doc, onJump };
}

async function openDrawer() {
  const drawer = await screen.findByRole("complementary", { name: "Diagram" });
  await userEvent.click(within(drawer).getByRole("button", { name: "Show diagram" }));
  return drawer;
}

const lastText = () => render.mock.calls.at(-1)?.[0] ?? "";

describe("RecordDiagram", () => {
  it("draws nothing (and loads no Mermaid) until opened", async () => {
    renderDiagram();
    const drawer = await screen.findByRole("complementary", { name: "Diagram" });
    expect(within(drawer).getByRole("button", { name: "Show diagram" })).toBeTruthy();
    expect(render).not.toHaveBeenCalled();
  });

  it("draws the draft with a title and description, and follows changes after a pause", async () => {
    const { doc } = renderDiagram();
    const drawer = await openDrawer();
    await waitFor(() => expect(render).toHaveBeenCalledTimes(1));
    expect(lastText()).toMatch(/^graph LR\n {2}n1\["HumanMadeObject<br\/>A vase"\]/);
    expect(render.mock.calls[0]?.[1]).toEqual({
      title: "Diagram of A vase",
      description: "Conceptual view: 1 node and 0 links; names and identifiers are not shown.",
    });
    const frame = within(drawer).getByTestId("diagram-frame");
    await waitFor(() =>
      expect(frame.querySelector("svg title")?.textContent).toBe("Diagram of A vase"),
    );

    vi.useFakeTimers();
    act(() => {
      addNode(doc, "produced_by", { type: "Production" });
    });
    act(() => {
      vi.advanceTimersByTime(DIAGRAM_DELAY - 1);
    });
    expect(render).toHaveBeenCalledTimes(1);
    act(() => {
      setScalar(doc, "identified_by[Name].content", "A tall vase");
    });
    act(() => {
      vi.advanceTimersByTime(DIAGRAM_DELAY);
    });
    vi.useRealTimers();
    await waitFor(() => expect(render).toHaveBeenCalledTimes(2));
    expect(lastText()).toContain('n2["Production"]');
    expect(lastText()).toContain("A tall vase");
  });

  it("switches to the full view and to a table with every node", async () => {
    const user = userEvent.setup();
    renderDiagram();
    const drawer = await openDrawer();
    await waitFor(() => expect(render).toHaveBeenCalledTimes(1));
    await user.click(within(drawer).getByRole("button", { name: "Full" }));
    await waitFor(() => expect(lastText()).toContain("content: A vase"));
    await user.click(within(drawer).getByRole("button", { name: "Table" }));
    const table = within(drawer).getByRole("table", { name: "Diagram nodes (2)" });
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(3);
    expect(within(rows[2] as HTMLElement).getByText("content: A vase")).toBeTruthy();
    expect(within(rows[2] as HTMLElement).getByText("n1 (identified_by)")).toBeTruthy();
    expect(within(drawer).queryByTestId("diagram-frame")).toBeNull();
    expect(within(drawer).getByRole("button", { name: "Download SVG" })).toHaveProperty(
      "disabled",
      true,
    );
  });

  it("goes to the form slot of a node, from the table and from the drawing", async () => {
    const user = userEvent.setup();
    const { onJump } = renderDiagram();
    const drawer = await openDrawer();
    await user.click(within(drawer).getByRole("button", { name: "Full" }));
    await waitFor(() => expect(lastText()).toContain("Name"));
    const frame = within(drawer).getByTestId("diagram-frame");
    const node = await waitFor(() => {
      const found = frame.querySelector('[data-diagram-node="n2"]');
      expect(found).not.toBeNull();
      return found as Element;
    });
    fireEvent.click(node);
    expect(onJump).toHaveBeenLastCalledWith("title");

    await user.click(within(drawer).getByRole("button", { name: "Table" }));
    onJump.mockClear();
    await user.click(within(drawer).getByRole("button", { name: "Show in form: n2" }));
    expect(onJump).toHaveBeenLastCalledWith("title");
  });

  it("goes to the entry that shows a node's IRI when the form has one", async () => {
    const user = userEvent.setup();
    const doc = draft({ dimension: [{ type: "Dimension", value: 3 }] });
    const { onJump } = renderDiagram(doc);
    const drawer = await openDrawer();
    await user.click(within(drawer).getByRole("button", { name: "Table" }));
    expect(within(drawer).getAllByRole("row")).toHaveLength(3);
    // The form's Dimension entry, as DimensionEntry renders it.
    const entry = document.createElement("div");
    const input = document.createElement("input");
    entry.append(input);
    entry.dataset.anchorIri = nodeIri(doc);
    entry.scrollIntoView = vi.fn();
    document.body.append(entry);
    await user.click(within(drawer).getByRole("button", { name: "Show in form: n2" }));
    expect(document.activeElement).toBe(input);
    expect(onJump).not.toHaveBeenCalled();
    entry.remove();
  });

  it("copies the diagram as a fenced Markdown block", async () => {
    const user = userEvent.setup();
    const writeText = vi.fn(() => Promise.resolve());
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    renderDiagram();
    const drawer = await openDrawer();
    await waitFor(() => expect(render).toHaveBeenCalled());
    await user.click(within(drawer).getByRole("button", { name: "Copy Markdown" }));
    expect(writeText).toHaveBeenCalledWith(`\`\`\`mermaid\n${lastText()}\`\`\`\n`);
    expect(within(drawer).getByRole("button", { name: "Copied" })).toBeTruthy();
  });

  it("downloads the drawing as an SVG file with its title and description", async () => {
    const user = userEvent.setup();
    let saved: Blob | null = null;
    vi.stubGlobal("URL", {
      ...URL,
      createObjectURL: (blob: Blob) => {
        saved = blob;
        return "blob:diagram";
      },
      revokeObjectURL: vi.fn(),
    });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    renderDiagram();
    const drawer = await openDrawer();
    const button = within(drawer).getByRole("button", { name: "Download SVG" });
    await waitFor(() => expect(button).toHaveProperty("disabled", false));
    await user.click(button);
    expect(click).toHaveBeenCalled();
    const anchor = click.mock.contexts[0] as HTMLAnchorElement;
    expect(anchor.download).toBe(`${ID}-conceptual.svg`);
    const file = saved as Blob | null;
    expect(file?.type).toBe("image/svg+xml");
    const text = await file?.text();
    expect(text).toContain("<title>Diagram of A vase</title>");
    expect(text).toContain("<desc>Conceptual view: 1 node and 0 links");
    click.mockRestore();
  });

  it("draws the draft again when the recognised concepts change (contract 1.19c)", async () => {
    const preferred = "https://data.test/id/preferred-terms";
    const doc = draft({
      identified_by: [
        { type: "Name", content: "Plain" },
        { type: "Name", content: "Main", classified_as: [{ id: preferred, type: "Type" }] },
      ],
    });
    let learn = (): void => undefined;
    function Diagram() {
      const [known, setKnown] = useState<EquivalentsOf>(() => NOTHING_KNOWN);
      learn = () => {
        setKnown(() => knownFrom({ [preferred]: ["http://vocab.getty.edu/aat/300404670"] }));
      };
      return (
        <RecordDiagram
          recordId={ID}
          doc={doc}
          labelLanguage={LANGUAGE}
          known={known}
          ready
          profile={PROFILE}
          onJump={vi.fn()}
        />
      );
    }
    renderWidget(<Diagram />, doc);
    await openDrawer();
    await waitFor(() => expect(lastText()).toContain('n1["HumanMadeObject<br/>Plain"]'));
    act(() => {
      learn();
    });
    await waitFor(() => expect(lastText()).toContain('n1["HumanMadeObject<br/>Main"]'));
  });
});

/** The internal node IRI of the draft's one Dimension. */
function nodeIri(doc: ReturnType<typeof draft>): string {
  const dimension = (project(doc).dimension as { id: string }[])[0];
  if (dimension === undefined) {
    throw new Error("no Dimension");
  }
  return dimension.id;
}
