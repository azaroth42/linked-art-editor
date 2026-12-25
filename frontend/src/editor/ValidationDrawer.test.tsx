import { act, cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch } from "../api/testing.ts";
import { addNode, setScalar } from "../crdt/paths.ts";
import { project } from "../crdt/project.ts";
import { hydrate } from "../crdt/hydrate.ts";
import { draft, RECORD_URI, renderWidget } from "../widgets/testing.tsx";
import { ReferenceNamesContext } from "./validation/DiagnosticList.tsx";
import { finding, PROFILE, servedSchema } from "./validation/testing.ts";
import { ValidationDrawer } from "./ValidationDrawer.tsx";
import { NOTHING_KNOWN } from "../vocab/concepts.ts";

const ID = "0192f0c1-7b1e-7c3a-9d2e-5a1b2c3d4e5f";
const CLASS = "HumanMadeObject";
const ACTIVITY = "Activity";
const EN = "en";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function renderDrawer(
  doc = draft({ _label: "A vase", "@context": CONTEXT }),
  labelLanguage = "en",
  names: ReadonlyMap<string, string> = new Map(),
) {
  const onJump = vi.fn();
  const onAnnounce = vi.fn();
  renderWidget(
    <ReferenceNamesContext.Provider value={names}>
      <ValidationDrawer
        recordId={ID}
        recordClass={CLASS}
        doc={doc}
        labelLanguage={labelLanguage}
        known={NOTHING_KNOWN}
        profile={PROFILE}
        ready
        onJump={onJump}
        onAnnounce={onAnnounce}
      />
    </ReferenceNamesContext.Provider>,
    doc,
  );
  return { doc, onJump, onAnnounce };
}

const CONTEXT = "https://linked.art/ns/v1/linked-art.json";

describe("ValidationDrawer", () => {
  it("checks the schema in the browser after each change and links findings to fields", async () => {
    const user = userEvent.setup();
    stubFetch({
      "GET /api/profiles/schema/HumanMadeObject": () =>
        Response.json(servedSchema("HumanMadeObject")),
    });
    const { doc, onJump } = renderDrawer(draft({ "@context": CONTEXT, _label: "A vase" }));
    const drawer = await screen.findByRole("complementary", { name: "Checks" });
    expect(
      await within(drawer).findByText("No structural problems. Validate to run every check."),
    ).toBeTruthy();

    // A Name whose content is a number: found after the pause, with a way to the Title field.
    act(() => {
      const key = addNode(doc, "identified_by[Name]", { content: "x" });
      setScalar(doc, "identified_by[Name].content", 42);
      expect(key).toBeTruthy();
    });
    const go = await within(drawer).findByRole("button", { name: "Go to Title" });
    expect(
      within(drawer).getByText("Error: This value does not match any of the forms allowed here."),
    ).toBeTruthy();
    await user.click(go);
    expect(onJump).toHaveBeenCalledWith("title");

    await user.click(within(drawer).getByRole("button", { name: /^Hide findings \(1 error/ }));
    expect(within(drawer).queryByRole("button", { name: "Go to Title" })).toBeNull();
  });

  it("a draft with a name and no _label has no missing-_label finding", async () => {
    stubFetch({
      "GET /api/profiles/schema/HumanMadeObject": () =>
        Response.json(servedSchema("HumanMadeObject")),
    });
    const doc = draft({ "@context": CONTEXT });
    act(() => {
      addNode(doc, "identified_by[Name]", { content: "A  vase " });
    });
    expect(project(doc)._label).toBeUndefined();
    renderDrawer(doc);
    const drawer = await screen.findByRole("complementary", { name: "Checks" });
    expect(
      await within(drawer).findByText("No structural problems. Validate to run every check."),
    ).toBeTruthy();
    expect(within(drawer).queryByText(/_label/)).toBeNull();
    // Nothing was written into the document for it.
    expect(project(doc)._label).toBeUndefined();
  });

  it("a draft with neither shows the name message and jumps to the title slot", async () => {
    const user = userEvent.setup();
    stubFetch({
      "GET /api/profiles/schema/HumanMadeObject": () =>
        Response.json(servedSchema("HumanMadeObject")),
    });
    const { doc, onJump } = renderDrawer(draft({ "@context": CONTEXT }));
    const drawer = await screen.findByRole("complementary", { name: "Checks" });
    const message = "Error: Give the record a name; its label is taken from the name.";
    const item = (await within(drawer).findByText(message)).closest("li") as HTMLElement;
    expect(item.dataset.code).toBe("LAE-SCHEMA-required");
    expect(within(drawer).queryByText("This applies to the record as a whole.")).toBeNull();
    await user.click(within(item).getByRole("button", { name: "Go to Title" }));
    expect(onJump).toHaveBeenCalledWith("title");

    // Typing a name makes the finding go away after the pause.
    act(() => {
      addNode(doc, "identified_by[Name]", { content: "A vase" });
    });
    await waitFor(() => expect(within(drawer).queryByText(message)).toBeNull());
    expect(
      within(drawer).getByText("No structural problems. Validate to run every check."),
    ).toBeTruthy();
  });

  it("validates on the server, announces the summary, and notices later changes", async () => {
    const user = userEvent.setup();
    const requests = stubFetch({
      "GET /api/profiles/schema/HumanMadeObject": () =>
        Response.json(servedSchema("HumanMadeObject")),
      [`POST /api/records/${ID}/draft/validate`]: () =>
        Response.json({
          ok: false,
          items: [
            finding("LAE-RULE-003", "/identified_by/0/content"),
            finding("LAE-SHACL-002", "/identified_by", "warning"),
          ],
          stubs: {},
          draft_states: [{ record_id: ID, draft_epoch: 0, last_update_id: 3 }],
        }),
    });
    const doc = draft({ "@context": CONTEXT, _label: "A vase" });
    act(() => {
      addNode(doc, "identified_by[Name]", { content: "" });
    });
    const { onAnnounce, onJump } = renderDrawer(doc);
    const drawer = await screen.findByRole("complementary", { name: "Checks" });
    expect(
      await within(drawer).findByText("No structural problems. Validate to run every check."),
    ).toBeTruthy();

    await user.click(within(drawer).getByRole("button", { name: "Validate" }));
    await waitFor(() =>
      expect(onAnnounce).toHaveBeenCalledWith("Validation finished: 1 error, 1 warning, no notes."),
    );
    expect(requests.map((request) => request.method)).toContain("POST");
    const items = within(drawer).getAllByRole("listitem");
    expect(items.map((item) => item.dataset.code)).toEqual(["LAE-RULE-003", "LAE-SHACL-002"]);
    expect(
      within(items[0] as HTMLElement).getByText(
        "Error: This text is empty. Enter a value or remove the entry.",
      ),
    ).toBeTruthy();
    await user.click(within(items[1] as HTMLElement).getByRole("button", { name: "Go to Title" }));
    expect(onJump).toHaveBeenCalledWith("title");

    act(() => {
      setScalar(doc, "identified_by[Name].content", "A vase");
    });
    expect(
      await within(drawer).findByText(
        "The draft has changed since it was last validated. Validate again to update these results.",
      ),
    ).toBeTruthy();
  });

  it("names a term its field does not offer, and keeps the technical text behind Details", async () => {
    // Issue #383: the finding used to print the term's address, the list's identifier and the
    // property path. The name comes from the draft, else from what was loaded with the record.
    const user = userEvent.setup();
    const picked = "https://data.test/id/picked";
    const loaded = "https://data.test/id/loaded";
    const nameless = "https://data.test/id/nameless";
    const notOffered = (index: number, uri: string) =>
      finding("LAE-VOCAB-002", `/classified_as/${String(index)}`, "warning", {
        uri,
        vocabulary_id: "vocab:object_types",
        path: "classified_as",
      });
    stubFetch({
      "GET /api/profiles/schema/HumanMadeObject": () =>
        Response.json(servedSchema("HumanMadeObject")),
      [`POST /api/records/${ID}/draft/validate`]: () =>
        Response.json({
          ok: true,
          items: [notOffered(0, picked), notOffered(1, loaded), notOffered(2, nameless)],
          stubs: {},
          draft_states: [{ record_id: ID, draft_epoch: 0, last_update_id: 3 }],
        }),
    });
    const doc = draft({
      "@context": CONTEXT,
      _label: "A vase",
      identified_by: [{ type: "Name", content: "A vase" }],
      classified_as: [
        { id: picked, type: "Type", _label: "Given name" },
        { id: loaded, type: "Type" },
        { id: nameless, type: "Type" },
      ],
    });
    renderDrawer(doc, "en", new Map([[loaded, "Family name"]]));
    const drawer = await screen.findByRole("complementary", { name: "Checks" });
    await user.click(within(drawer).getByRole("button", { name: "Validate" }));
    const items = await within(drawer).findAllByRole("listitem");
    expect(items.map((item) => item.querySelector("span")?.textContent)).toEqual([
      "Warning: “Given name” is not one of the terms this field offers.",
      "Warning: “Family name” is not one of the terms this field offers.",
      "Warning: A term that has no name here is not one of the terms this field offers.",
    ]);
    const details = (items[0] as HTMLElement).querySelector("details");
    expect(details?.open).toBe(false);
    expect(details?.querySelector("summary")?.textContent).toBe("Details");
    expect(details?.textContent).toContain(
      `${picked} is not in the value set vocab:object_types used for classified_as.`,
    );
    expect(details?.textContent).toContain("Location in the record: /classified_as/0");
  });

  it("lists the findings of new records the draft refers to", async () => {
    const user = userEvent.setup();
    const stub = "0192f0c1-7b1e-7c3a-9d2e-00000000e5b1";
    let checks = 0;
    stubFetch({
      "GET /api/profiles/schema/HumanMadeObject": () =>
        Response.json(servedSchema("HumanMadeObject")),
      [`POST /api/records/${ID}/draft/validate`]: () => {
        checks += 1;
        const found =
          checks === 1 ? [finding("LAE-RULE-003", "/identified_by/0/content")] : ([] as const);
        return Response.json({
          ok: true,
          items: [],
          stubs: { [stub]: { ok: found.length === 0, items: found } },
          draft_states: [
            { record_id: ID, draft_epoch: 0, last_update_id: 3 },
            { record_id: stub, draft_epoch: 0, last_update_id: 1 },
          ],
        });
      },
    });
    const doc = draft({ "@context": CONTEXT, _label: "A vase" });
    act(() => {
      addNode(doc, "identified_by[Name]", { content: "A vase" });
    });
    const { onAnnounce } = renderDrawer(doc);
    const drawer = await screen.findByRole("complementary", { name: "Checks" });
    await within(drawer).findByText("No structural problems. Validate to run every check.");

    await user.click(within(drawer).getByRole("button", { name: "Validate" }));
    await waitFor(() =>
      expect(onAnnounce).toHaveBeenCalledWith(
        "Validation finished: 1 error, no warnings, no notes.",
      ),
    );
    const [item] = within(drawer).getAllByRole("listitem");
    expect(item?.dataset.code).toBe("LAE-RULE-003");
    expect(
      within(item as HTMLElement).getByText(
        `In the new record ${stub}, which this record refers to.`,
      ),
    ).toBeTruthy();
    expect(within(item as HTMLElement).queryByRole("button", { name: /^Go to/ })).toBeNull();
    expect(within(drawer).queryByText("No problems found.")).toBeNull();

    // Once the new record has none either, there are no problems.
    await user.click(within(drawer).getByRole("button", { name: "Validate" }));
    expect(await within(drawer).findByText("No problems found.")).toBeTruthy();
  });

  it("says when the server cannot validate", async () => {
    const user = userEvent.setup();
    stubFetch({
      "GET /api/profiles/schema/HumanMadeObject": () =>
        Response.json(servedSchema("HumanMadeObject")),
      [`POST /api/records/${ID}/draft/validate`]: () =>
        Response.json(
          { code: "LAE-VALID-001", path: `/api/records/${ID}/draft/validate`, params: {} },
          { status: 503 },
        ),
    });
    renderDrawer();
    const drawer = await screen.findByRole("complementary", { name: "Checks" });
    await user.click(within(drawer).getByRole("button", { name: "Validate" }));
    expect(
      await within(drawer).findByText("Drafts cannot be read right now. Please try again later."),
    ).toBeTruthy();
  });

  it("checks a provenance activity against provenance.json (issue #209)", async () => {
    const provenance = "http://vocab.getty.edu/aat/300055863";
    const requests = stubFetch({
      "GET /api/profiles/schema/Activity": (request) =>
        Response.json(
          new URL(request.url).searchParams.getAll("classified_as").includes(provenance)
            ? servedSchema("Activity", "provenance.json")
            : servedSchema("Activity"),
        ),
    });
    const doc = hydrate({
      "@context": CONTEXT,
      id: RECORD_URI,
      type: "Activity",
      _label: "Purchase of Spring",
      identified_by: [{ type: "Name", content: "Purchase of Spring" }],
      classified_as: [{ id: provenance, type: "Type" }],
      part: [
        {
          type: "Acquisition",
          transferred_title_of: [{ id: "https://data.test/id/spring", type: "HumanMadeObject" }],
        },
      ],
    });
    renderWidget(
      <ValidationDrawer
        recordId={ID}
        recordClass={ACTIVITY}
        doc={doc}
        labelLanguage={EN}
        known={NOTHING_KNOWN}
        profile={PROFILE}
        ready
        onJump={vi.fn()}
        onAnnounce={vi.fn()}
      />,
      doc,
    );
    const drawer = await screen.findByRole("complementary", { name: "Checks" });
    // `event.json` has no `part`: checked against it, the acquisition would be a finding.
    expect(
      await within(drawer).findByText("No structural problems. Validate to run every check."),
    ).toBeTruthy();
    const asked = requests.map((request) => new URL(request.url));
    expect(asked.map((url) => url.searchParams.getAll("classified_as"))).toEqual([[provenance]]);
  });
});
