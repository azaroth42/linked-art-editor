import { cleanup, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as Y from "yjs";

import { stubFetch } from "../api/testing.ts";
import { hydrate } from "../crdt/hydrate.ts";
import { recordMap } from "../crdt/project.ts";
import { stubLocaleFetch } from "../i18n/testing.ts";
import { ORIGIN, projected, RECORD_URI, renderWidget, slot } from "./testing.tsx";
import { TextWidget } from "./TextWidget.tsx";

const CONTENT = slot({
  id: "content",
  label: { en: "Text Content" },
  path: "content",
  widget: "text",
  multiple: false,
});
const FORMAT = slot({
  id: "format",
  label: { en: "Media Type" },
  path: "format",
  widget: "text",
  multiple: false,
});

function text(content: Record<string, unknown> = {}): Y.Doc {
  return hydrate({ id: RECORD_URI, type: "LinguisticObject", ...content });
}

beforeEach(() => {
  stubLocaleFetch();
  stubFetch({});
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("TextWidget (issue #204: a text's content and format)", () => {
  it("edits a text's content, a Y.Text, in a text area", async () => {
    const user = userEvent.setup();
    const doc = text({ content: "Dear Sir," });
    renderWidget(<TextWidget slot={CONTENT} base={null} />, doc, {
      recordClass: "LinguisticObject",
    });
    const area = await screen.findByLabelText("Text Content");
    expect(area.tagName).toBe("TEXTAREA");
    expect((area as HTMLTextAreaElement).value).toBe("Dear Sir,");
    await user.type(area, " thank you");
    expect(projected(doc).content).toBe("Dear Sir, thank you");
    expect(recordMap(doc).get("content")).toBeInstanceOf(Y.Text);
    // A change made elsewhere shows without replacing the field's own edits.
    doc.transact(() => {
      (recordMap(doc).get("content") as Y.Text).insert(0, "> ");
    }, "remote");
    await waitFor(() => expect((area as HTMLTextAreaElement).value).toBe("> Dear Sir, thank you"));
    await user.clear(area);
    expect(projected(doc).content).toBeUndefined();
  });

  it("edits a text's format as a one-line value", async () => {
    const user = userEvent.setup();
    const doc = text();
    const undo = new Y.UndoManager(recordMap(doc), { trackedOrigins: new Set([ORIGIN]) });
    renderWidget(<TextWidget slot={FORMAT} base={null} />, doc, {
      recordClass: "LinguisticObject",
    });
    const field = await screen.findByLabelText("Media Type");
    expect(field.tagName).toBe("INPUT");
    await user.type(field, "text/plain");
    expect(projected(doc).format).toBe("text/plain");
    expect(undo.undoStack.length).toBeGreaterThan(0);
  });
});
