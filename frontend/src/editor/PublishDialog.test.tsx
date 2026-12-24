import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type {
  Change,
  Diagnostic,
  DraftState,
  DraftValidation,
  SemanticDiff,
} from "../api/hooks/publishing.ts";
import { errorResponse, type Handler, stubFetch } from "../api/testing.ts";
import { draft, RECORD_URI, renderWidget } from "../widgets/testing.tsx";
import { EditsNotSavedError } from "../crdt/useRecordDoc.ts";
import { PublishDialog } from "./PublishDialog.tsx";
import { finding, PROFILE } from "./validation/testing.ts";

const ID = "0192f0c1-7b1e-7c3a-9d2e-5a1b2c3d4e5f";
const STUB = "0192f0c1-7b1e-7c3a-9d2e-00000000e5b1";
const NAME = `${RECORD_URI}/node/01937a4e-0000-7000-8000-000000000001`;
const NEW_NODE = `${RECORD_URI}/node/01937a4e-0000-7000-8000-000000000002`;
const PUBLISH = `POST /api/records/${ID}/publish`;
const VALIDATE = `POST /api/records/${ID}/draft/validate`;
const DIFF = `POST /api/records/${ID}/draft/diff`;

const nameStep = {
  property: "identified_by",
  key: NAME,
  id: NAME,
  type: "Name",
  classified_as: null,
  label: null,
};

const CHANGES: Change[] = [
  {
    kind: "update_literal",
    path: `identified_by[Name].content`,
    parent: [nameStep],
    property: "content",
    op: "change",
    key: null,
    before: null,
    old: "Untitled",
    new: "A Fine Vase",
    text_edit: null,
  },
  {
    kind: "add_ref",
    path: "made_of",
    parent: [],
    property: "made_of",
    key: "http://vocab.getty.edu/aat/300010662",
    before: null,
    uri: "http://vocab.getty.edu/aat/300010662",
    type: "Material",
    label: "porcelain",
    value: {},
  },
  {
    // An empty nested node added on its own arrives as a reference to its node IRI (1.14 §8).
    kind: "add_ref",
    path: "dimension",
    parent: [],
    property: "dimension",
    key: NEW_NODE,
    before: null,
    uri: NEW_NODE,
    type: "Dimension",
    label: null,
    value: { id: NEW_NODE, type: "Dimension" },
  },
  {
    kind: "remove_node",
    path: "identified_by",
    parent: [],
    property: "identified_by",
    key: "x",
    node_type: "Identifier",
    node_id: "x",
    summary_fields: { content: "1990.1" },
    value: {},
  },
  {
    kind: "reorder",
    path: "referred_to_by",
    parent: [],
    property: "referred_to_by",
    order: ["b", "a"],
    previous: ["a", "b"],
  },
];

function diff(changes: Change[] = CHANGES): SemanticDiff {
  return { record_id: ID, from_version: 1, to_version: null, draft_epoch: 3, changes };
}

/** The draft as the dialog's findings were made in. */
const SNAPSHOT = {
  id: RECORD_URI,
  type: "HumanMadeObject",
  identified_by: [{ id: NAME, type: "Name", content: "" }],
};

const PUBLISHED = { version: 2, published: [ID], draft_epoch: 4 };

/** The state of the draft a check saw (validate's `draft_states`). */
function states(lastUpdateId = 81234, stub: string | null = null): DraftState[] {
  const own = { record_id: ID, draft_epoch: 3, last_update_id: lastUpdateId };
  return stub === null ? [own] : [own, { record_id: stub, draft_epoch: 0, last_update_id: 17 }];
}

/** A validate answer (`DraftValidation`). */
function validation(
  items: Diagnostic[] = [],
  {
    stubs = {},
    draftStates = states(),
  }: { stubs?: Record<string, Diagnostic[]>; draftStates?: DraftState[] } = {},
): DraftValidation {
  const ok = (found: Diagnostic[]) => found.every((item) => item.severity !== "violation");
  return {
    items,
    ok: ok(items),
    stubs: Object.fromEntries(
      Object.entries(stubs).map(([id, found]) => [id, { items: found, ok: ok(found) }]),
    ),
    draft_states: draftStates,
  };
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function renderDialog(
  routes: Record<string, Handler>,
  whenSaved: () => Promise<void> = () => Promise.resolve(),
) {
  const requests = stubFetch({
    [DIFF]: () => Response.json(diff()),
    ...routes,
  });
  const props = { onClose: vi.fn(), onPublished: vi.fn(), onJump: vi.fn() };
  const doc = draft({ identified_by: [{ id: NAME, type: "Name", content: "" }] });
  renderWidget(
    <PublishDialog
      recordId={ID}
      recordUri={RECORD_URI}
      profile={PROFILE}
      snapshot={() => SNAPSHOT}
      whenSaved={whenSaved}
      {...props}
    />,
    doc,
  );
  return { requests, ...props };
}

async function bodyOf(requests: Request[], route: string): Promise<unknown[]> {
  const [method, path] = route.split(" ");
  const matching = requests.filter(
    (request) => request.method === method && new URL(request.url).pathname === path,
  );
  return Promise.all(matching.map((request) => request.clone().json() as Promise<unknown>));
}

describe("PublishDialog", () => {
  it("checks the draft only once the server has this editor's edits", async () => {
    let saved: () => void = () => undefined;
    const { requests } = renderDialog(
      { [VALIDATE]: () => Response.json(validation()) },
      () => new Promise<void>((resolve) => (saved = resolve)),
    );
    const dialog = await screen.findByRole("dialog", { name: "Publish this record" });
    await within(dialog).findByText("Checking the draft…");
    expect(requests).toEqual([]);
    saved();
    await within(dialog).findByTestId("change-list");
    expect(requests).toHaveLength(2);
  });

  it("does not check, or publish, while the server lacks this editor's edits", async () => {
    const user = userEvent.setup();
    let connected = false;
    const { requests } = renderDialog({ [VALIDATE]: () => Response.json(validation()) }, () =>
      connected ? Promise.resolve() : Promise.reject(new EditsNotSavedError("not connected")),
    );
    const dialog = await screen.findByRole("dialog", { name: "Publish this record" });
    await within(dialog).findByText(/^Your latest changes have not been saved on the server yet/);
    const publish = within(dialog).getByRole("button", { name: "Publish" }) as HTMLButtonElement;
    expect(publish.disabled).toBe(true);
    expect(requests).toEqual([]);

    connected = true;
    await user.click(within(dialog).getByRole("button", { name: "Check the draft again" }));
    await within(dialog).findByTestId("change-list");
    expect(publish.disabled).toBe(false);
  });

  it("shows the changes, asks for every warning, and publishes with the accepted ones", async () => {
    const user = userEvent.setup();
    const { requests, onPublished } = renderDialog({
      [VALIDATE]: () =>
        Response.json(validation([finding("LAE-SHACL-002", "/identified_by", "warning")])),
      [PUBLISH]: () => Response.json(PUBLISHED),
    });
    const dialog = await screen.findByRole("dialog", { name: "Publish this record" });
    const changes = await within(dialog).findByTestId("change-list");
    expect(
      within(changes)
        .getAllByRole("listitem")
        .map((item) => item.firstChild?.textContent),
    ).toEqual([
      "Title: changed from “Untitled” to “A Fine Vase”",
      "Materials: added porcelain (Material)",
      "Dimensions: added Dimension",
      "Identifiers: removed Identifier “1990.1”",
      "referred_to_by: changed the order",
    ]);
    expect(
      within(dialog).getByRole("heading", { name: "5 changes since the published version" }),
    ).toBeTruthy();

    const publish = within(dialog).getByRole("button", { name: "Publish" });
    expect((publish as HTMLButtonElement).disabled).toBe(true);
    const warning = within(dialog).getByRole("checkbox", {
      name: "Publish anyway: One of the object's Names should be classified as Primary Name.",
    });
    await user.click(warning);
    await user.type(within(dialog).getByLabelText("Summary of changes (optional)"), "Retitled");
    expect((publish as HTMLButtonElement).disabled).toBe(false);
    await user.click(publish);

    await waitFor(() => expect(onPublished).toHaveBeenCalledWith(PUBLISHED));
    expect(await bodyOf(requests, PUBLISH)).toEqual([
      {
        summary: "Retitled",
        accepted_warnings: [{ code: "LAE-SHACL-002", path: "/identified_by" }],
        draft_states: states(),
      },
    ]);
  });

  it("publishes with the draft states of the review it shows", async () => {
    const user = userEvent.setup();
    const shown = states(4242, STUB);
    const { requests, onPublished } = renderDialog({
      [VALIDATE]: () => Response.json(validation([], { draftStates: shown })),
      [PUBLISH]: () => Response.json(PUBLISHED),
    });
    const dialog = await screen.findByRole("dialog", { name: "Publish this record" });
    await within(dialog).findByTestId("change-list");
    await user.click(within(dialog).getByRole("button", { name: "Publish" }));
    await waitFor(() => expect(onPublished).toHaveBeenCalledWith(PUBLISHED));
    expect(await bodyOf(requests, PUBLISH)).toEqual([
      { summary: "", accepted_warnings: [], draft_states: shown },
    ]);
  });

  it("shows the warnings and violations of new records the draft refers to before publishing", async () => {
    const user = userEvent.setup();
    const stubWarning = finding("LAE-SHACL-020", "/identified_by", "warning");
    const { requests, onPublished } = renderDialog({
      [VALIDATE]: () =>
        Response.json(
          validation([], { stubs: { [STUB]: [stubWarning] }, draftStates: states(1, STUB) }),
        ),
      [PUBLISH]: () => Response.json(PUBLISHED),
    });
    const dialog = await screen.findByRole("dialog", { name: "Publish this record" });
    await within(dialog).findByTestId("change-list");
    const publish = within(dialog).getByRole("button", { name: "Publish" }) as HTMLButtonElement;
    expect(publish.disabled).toBe(true);
    await user.click(
      within(dialog).getByRole("checkbox", {
        name: `Publish anyway (new record ${STUB}): A concept should have at least one Name in identified_by.`,
      }),
    );
    await user.click(publish);
    await waitFor(() => expect(onPublished).toHaveBeenCalledWith(PUBLISHED));
    expect(await bodyOf(requests, PUBLISH)).toEqual([
      {
        summary: "",
        accepted_warnings: [{ code: "LAE-SHACL-020", path: "/identified_by", record_id: STUB }],
        draft_states: states(1, STUB),
      },
    ]);
    cleanup();
    vi.unstubAllGlobals();

    // A violation in a new record keeps Publish disabled; it names that record, with no way to
    // a field of this form.
    const blocked = renderDialog({
      [VALIDATE]: () =>
        Response.json(
          validation([], {
            stubs: { [STUB]: [finding("LAE-RULE-003", "/identified_by/0/content")] },
            draftStates: states(1, STUB),
          }),
        ),
    });
    const again = await screen.findByRole("dialog", { name: "Publish this record" });
    const errors = await within(again).findByRole("region", { name: "Errors to fix" });
    expect(
      within(errors).getByText("Error: This text is empty. Enter a value or remove the entry."),
    ).toBeTruthy();
    expect(
      within(errors).getByText(`In the new record ${STUB}, which this record refers to.`),
    ).toBeTruthy();
    expect(within(errors).queryByRole("button", { name: /^Go to/ })).toBeNull();
    expect(
      (within(again).getByRole("button", { name: "Publish" }) as HTMLButtonElement).disabled,
    ).toBe(true);
    expect(await bodyOf(blocked.requests, PUBLISH)).toEqual([]);
  });

  it("blocks on violations and leads to their fields", async () => {
    const user = userEvent.setup();
    const { onJump, requests } = renderDialog({
      [VALIDATE]: () =>
        Response.json(validation([finding("LAE-RULE-003", "/identified_by/0/content")])),
    });
    const dialog = await screen.findByRole("dialog", { name: "Publish this record" });
    const errors = await within(dialog).findByRole("region", { name: "Errors to fix" });
    expect(
      within(errors).getByText("Error: This text is empty. Enter a value or remove the entry."),
    ).toBeTruthy();
    expect(
      (within(dialog).getByRole("button", { name: "Publish" }) as HTMLButtonElement).disabled,
    ).toBe(true);
    await user.click(within(errors).getByRole("button", { name: "Go to Title" }));
    expect(onJump).toHaveBeenCalledWith("title");
    expect(await bodyOf(requests, PUBLISH)).toEqual([]);
  });

  it("adds the warnings of a bundled new record that publish reports, for that record", async () => {
    const user = userEvent.setup();
    let calls = 0;
    const stubWarning = finding("LAE-SHACL-020", "/identified_by", "warning");
    const { requests, onPublished } = renderDialog({
      [VALIDATE]: () => Response.json(validation()),
      [PUBLISH]: () => {
        calls += 1;
        return calls === 1
          ? errorResponse(409, "LAE-PUB-002", `/api/records/${ID}/publish`, {
              records: { [STUB]: [stubWarning] },
              unaccepted: [{ record_id: STUB, code: "LAE-SHACL-020", path: "/identified_by" }],
            })
          : Response.json(PUBLISHED);
      },
    });
    const dialog = await screen.findByRole("dialog", { name: "Publish this record" });
    await within(dialog).findByTestId("change-list");
    await user.click(within(dialog).getByRole("button", { name: "Publish" }));
    expect(
      await within(dialog).findByText(
        "This draft has warnings. Review them and confirm to publish anyway.",
      ),
    ).toBeTruthy();
    const publish = within(dialog).getByRole("button", { name: "Publish" }) as HTMLButtonElement;
    expect(publish.disabled).toBe(true);
    await user.click(
      within(dialog).getByRole("checkbox", {
        name: `Publish anyway (new record ${STUB}): A concept should have at least one Name in identified_by.`,
      }),
    );
    await user.click(publish);
    await waitFor(() => expect(onPublished).toHaveBeenCalledWith(PUBLISHED));
    const bodies = await bodyOf(requests, PUBLISH);
    expect(bodies[1]).toEqual({
      summary: "",
      accepted_warnings: [{ code: "LAE-SHACL-020", path: "/identified_by", record_id: STUB }],
      draft_states: states(),
    });
  });

  it("checks again by itself when the draft changed, and asks for every warning again", async () => {
    const user = userEvent.setup();
    const warning = finding("LAE-SHACL-002", "/identified_by", "warning");
    const stateA = states(100);
    const stateB = states(101);
    let checks = 0;
    let publishes = 0;
    const { requests, onPublished } = renderDialog({
      [VALIDATE]: () => {
        checks += 1;
        return Response.json(
          validation([warning], { draftStates: checks === 1 ? stateA : stateB }),
        );
      },
      [PUBLISH]: () => {
        publishes += 1;
        return publishes === 1
          ? errorResponse(409, "LAE-PUB-004", `/api/records/${ID}/publish`, { id: ID })
          : Response.json(PUBLISHED);
      },
    });
    const dialog = await screen.findByRole("dialog", { name: "Publish this record" });
    await within(dialog).findByTestId("change-list");
    const name = "Publish anyway: One of the object's Names should be classified as Primary Name.";
    await user.click(within(dialog).getByRole("checkbox", { name }));
    const publish = within(dialog).getByRole("button", { name: "Publish" }) as HTMLButtonElement;
    expect(publish.disabled).toBe(false);
    await user.click(publish);

    // No click: the draft is checked again, the notice says so, the tick is gone.
    expect(
      await within(dialog).findByText(
        "The draft changed after it was checked, so nothing was published. It has been checked again: review the findings, confirm each warning again, and publish.",
      ),
    ).toBeTruthy();
    await waitFor(() => expect(checks).toBe(2));
    const paths = () =>
      requests.map((request) => `${request.method} ${new URL(request.url).pathname}`);
    await waitFor(() => expect(paths().filter((path) => path === DIFF)).toHaveLength(2));
    const ticked = (await within(dialog).findByRole("checkbox", { name })) as HTMLInputElement;
    await waitFor(() => expect(ticked.checked).toBe(false));
    expect(publish.disabled).toBe(true);
    expect(publishes).toBe(1);

    await user.click(ticked);
    expect(publish.disabled).toBe(false);
    await user.click(publish);
    await waitFor(() => expect(onPublished).toHaveBeenCalledWith(PUBLISHED));
    const bodies = await bodyOf(requests, PUBLISH);
    expect(bodies.map((body) => (body as { draft_states: DraftState[] }).draft_states)).toEqual([
      stateA,
      stateB,
    ]);
  });

  it("does not claim a new check, or keep the old one, when the check after a change fails", async () => {
    const user = userEvent.setup();
    const warning = finding("LAE-SHACL-002", "/identified_by", "warning");
    let checks = 0;
    let publishes = 0;
    const { requests, onPublished } = renderDialog({
      [VALIDATE]: () => {
        checks += 1;
        return checks === 2
          ? errorResponse(503, "LAE-CRDT-009", `/api/records/${ID}/draft/validate`, {})
          : Response.json(validation([warning], { draftStates: states(99 + checks) }));
      },
      [PUBLISH]: () => {
        publishes += 1;
        return publishes === 1
          ? errorResponse(409, "LAE-PUB-004", `/api/records/${ID}/publish`, { id: ID })
          : Response.json(PUBLISHED);
      },
    });
    const dialog = await screen.findByRole("dialog", { name: "Publish this record" });
    await within(dialog).findByTestId("change-list");
    const name = "Publish anyway: One of the object's Names should be classified as Primary Name.";
    await user.click(within(dialog).getByRole("checkbox", { name }));
    const publish = within(dialog).getByRole("button", { name: "Publish" }) as HTMLButtonElement;
    await user.click(publish);
    await waitFor(() => expect(checks).toBe(2));
    await waitFor(() => expect(within(dialog).queryByText("Checking the draft…")).toBeNull());

    // The draft was not checked again: the dialog must not say it was, nor show the findings
    // and ticks of the check that was refused as if they were current.
    expect(within(dialog).queryByText(/It has been checked again/)).toBeNull();
    expect(within(dialog).queryByRole("checkbox", { name })).toBeNull();
    expect(within(dialog).getByText(/The draft changed after it was checked/)).toBeTruthy();
    expect(within(dialog).getByText(/Live editing is unavailable right now/)).toBeTruthy();
    expect(publish.disabled).toBe(true);
    expect(publishes).toBe(1);

    // Checking again is offered; the check that then loads is a new one, with no tick.
    await user.click(within(dialog).getByRole("button", { name: "Check the draft again" }));
    const ticked = (await within(dialog).findByRole("checkbox", { name })) as HTMLInputElement;
    expect(checks).toBe(3);
    expect(ticked.checked).toBe(false);
    expect(within(dialog).getByText(/It has been checked again/)).toBeTruthy();
    expect(publish.disabled).toBe(true);
    await user.click(ticked);
    await user.click(publish);
    await waitFor(() => expect(onPublished).toHaveBeenCalledWith(PUBLISHED));
    const bodies = await bodyOf(requests, PUBLISH);
    expect(bodies.map((body) => (body as { draft_states: DraftState[] }).draft_states)).toEqual([
      states(100),
      states(102),
    ]);
  });

  it("explains a draft based on an older version (stale) and other refusals", async () => {
    const user = userEvent.setup();
    renderDialog({
      [VALIDATE]: () => Response.json(validation()),
      [PUBLISH]: () =>
        errorResponse(409, "LAE-PUB-006", `/api/records/${ID}/publish`, {
          id: ID,
          base_version: 1,
          version: 2,
        }),
    });
    const dialog = await screen.findByRole("dialog", { name: "Publish this record" });
    await within(dialog).findByTestId("change-list");
    await user.click(within(dialog).getByRole("button", { name: "Publish" }));
    expect(
      await within(dialog).findByText(
        "This draft was started from version 1, but the record is now at version 2. Discard the draft and make the changes again.",
      ),
    ).toBeTruthy();
  });

  it("says when the draft cannot be checked", async () => {
    renderDialog({
      [VALIDATE]: () =>
        errorResponse(404, "LAE-VALID-002", `/api/records/${ID}/draft/validate`, { id: ID }),
    });
    const dialog = await screen.findByRole("dialog", { name: "Publish this record" });
    expect(await within(dialog).findByText("This record has no draft to validate.")).toBeTruthy();
    expect(
      (within(dialog).getByRole("button", { name: "Publish" }) as HTMLButtonElement).disabled,
    ).toBe(true);
  });

  it("says when nothing has changed", async () => {
    stubFetch({});
    renderDialog({
      [VALIDATE]: () => Response.json(validation()),
      [DIFF]: () => Response.json(diff([])),
    });
    const dialog = await screen.findByRole("dialog", { name: "Publish this record" });
    expect(
      await within(dialog).findByText("Nothing has changed since the published version."),
    ).toBeTruthy();
  });
});
