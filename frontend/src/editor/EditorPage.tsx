import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useLocation, useNavigate, useParams } from "react-router";

import { ApiError } from "../api/client.ts";
import type { DeleteResult } from "../api/hooks/curation.ts";
import { useProfile, useProfileClasses } from "../api/hooks/editing.ts";
import type { DiscardResult, PublishResult } from "../api/hooks/publishing.ts";
import { useEditorRecord } from "../api/hooks/records.ts";
import { useRevisions } from "../api/hooks/revisions.ts";
import {
  MESSAGE_ERROR,
  MESSAGE_INFO,
  MESSAGE_WARNING,
  PANEL_HEADING,
  PRIMARY_BUTTON,
  SECONDARY_BUTTON,
  SHEET,
  STANDALONE_LINK,
  BADGE_DANGER,
  BADGE_WARNING,
  TOOL_AREA,
  TOOLBAR,
} from "../app/styles.ts";
import { useAuth } from "../app/useAuth.ts";
import { useErrorMessage } from "../app/useErrorMessage.ts";
import { projectDraft } from "../crdt/derivedLabel.ts";
import { RawInspector } from "../crdt/RawInspector.tsx";
import type { JsonObject } from "../crdt/rules.ts";
import {
  CLOSE_STALE_EPOCH,
  CLOSE_UNPROJECTABLE_UPDATE,
  CLOSE_UNREADABLE_DRAFT,
  EditsNotSavedError,
  useRecordDoc,
} from "../crdt/useRecordDoc.ts";
import { RecordDiagram } from "../diagram/RecordDiagram.tsx";
import { useVocabBundle } from "../vocab/useVocabBundle.ts";
import { collectReferenceLabels, localized } from "../widgets/vocab.ts";
import { CommentAnchorContext, type CommentAnchors } from "../widgets/commentAnchor.tsx";
import { EntityWorkbench } from "../workbench/EntityWorkbench.tsx";
import { entityFromRecord } from "../workbench/refPayload.ts";
import { rememberRecent } from "../workbench/workbenchStore.ts";
import { BacklinksPanel } from "./BacklinksPanel.tsx";
import { ObjectProvenancePanel } from "./ObjectProvenancePanel.tsx";
import { CommentThreads, type PendingAnchor } from "./CommentThreads.tsx";
import { CreateSimilarButton } from "./CreateSimilarButton.tsx";
import { DeleteButton } from "./DeleteButton.tsx";
import { DiscardButton } from "./DiscardButton.tsx";
import { DropProvider } from "./DropProvider.tsx";
import { UnmergeButton } from "./UnmergeButton.tsx";
import { FOCUS_PARAM, historyPath, publicRecordPath, revertedFrom } from "./links.ts";
import { PresenceList } from "./PresenceList.tsx";
import { ProfileRenderer } from "./ProfileRenderer.tsx";
import { PublishDialog } from "./PublishDialog.tsx";
import { mayCarryUrl } from "./introspection.ts";
import { RecordHeading } from "./RecordHeading.tsx";
import { type RecordTool, RecordToolsBar } from "./RecordTools.tsx";
import { type NavTarget, SectionNav, sectionSelector } from "./SectionNav.tsx";
import type { SlotFocus, SlotFocusRequest } from "./slotFocus.ts";
import { StaleEpochDialog } from "./StaleEpochDialog.tsx";
import { UnprojectableUpdateDialog } from "./UnprojectableUpdateDialog.tsx";
import { UrlDropZone } from "./UrlDropZone.tsx";
import { pointerSteps, slotForSteps } from "./validation/locate.ts";
import { useRecognisedConcepts } from "../vocab/useRecognisedConcepts.ts";
import { ReferenceNamesContext } from "./validation/DiagnosticList.tsx";
import { ValidationDrawer } from "./ValidationDrawer.tsx";
import { WatchButton } from "./WatchButton.tsx";

const INSPECTOR_ID = "raw-inspector";
/** The tools above the form (`RecordToolsBar`): checks and diagram, add from a web address, context. */
type ToolId = "checks" | "add" | "context";
const NO_TOOLS: ReadonlySet<ToolId> = new Set();
const ADD_TOOL: ToolId = "add";
/** Final close codes the page explains (ADR-0027); others get a generic message. */
const KNOWN_CLOSE_CODES = new Set([
  4400,
  4401,
  4403,
  4404,
  4410,
  CLOSE_UNPROJECTABLE_UPDATE,
  CLOSE_UNREADABLE_DRAFT,
]);

/**
 * `/edit/:id`: the record editor. Step 1.17 connects it to the live draft (`useRecordDoc`):
 * connection state, presence, scoped undo/redo and the raw JSON-LD inspector. Step 1.18 loads
 * the UI Profile of the record's class and the Value Set bundle and renders the form with
 * `ProfileRenderer`. Step 1.19 adds the validation drawer, the Publish dialog and Discard.
 *
 * Publish and discard end the draft's epoch on purpose: `crdt-ws` then closes this page's socket
 * with 4409 like any other client's, which here is expected, not "replaced elsewhere". The
 * editor reloads the record (a new epoch, so a new document) instead of showing the stale-epoch
 * dialog. The page's one live region announces the validation summary and the publish result,
 * nothing else (spec §6.9).
 *
 * Opened by a revert (Step 1.20, navigation state `revertedFrom`), the page loads the new epoch
 * like any other and says, for as long as that draft lasts, that the draft holds the old version
 * and that nothing is published until it is.
 *
 * Step 2.5: the Backlinks panel (collapsed until opened) and, for users with `delete` on a record
 * that has been published, "Delete record". A delete refused because other records refer to this
 * one shows the reason with the panel expanded and reloaded. A deleted record (410, or deleted
 * here) shows that it is deleted, with the link to its history; no draft is opened. `?focus=`
 * names a field by JSON Pointer (the panel's "Unlink" in another record): once the form is ready
 * the editor goes to that field, as for a diagnostic.
 *
 * Step 2.9: "Watch" in the record header, and the Comments panel (`CommentThreads`) for users
 * who may edit drafts; a form entry with a node IRI (`data-anchor-iri`, a Dimension) offers
 * "Comment on …", which opens a new thread on that node.
 *
 * Step 2.10: "Create similar" in the record header, for users who may edit drafts, on a record
 * that has been published (`CreateSimilarButton`): it opens the new copy in the editor.
 *
 * Step 2.11: the Entity Workbench beside the form, for users who may edit drafts: records from
 * search, recently opened ones (this record is added when it loads) and pinned ones, dragged onto
 * a slot or linked to one with "Link to slot…" (`DropProvider`, `dropTargets.ts`). The live region
 * also announces what a drop or link did.
 *
 * Issue #343: the page has three kinds of area (docs/design.md, "The editor page"). The entry
 * fields are one raised sheet; checks and diagram, adding from a web address, and references and
 * comments are flat tool areas above it.
 */
export function EditorPage() {
  // `graph` is the diagram's (`RecordDiagram`), which mounts only once the record has loaded: load
  // it with the page, so that the page does not suspend again then and blank itself (issue #258).
  const { t, i18n } = useTranslation(["editor", "errors", "graph"]);
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const location = useLocation();
  const errorMessage = useErrorMessage();
  const { user, can } = useAuth();
  const record = useEditorRecord(id);
  /** Deleted by this page, or found deleted (410): no draft is opened. */
  const [deletedHere, setDeletedHere] = useState(false);
  const deleted = deletedHere || (record.error instanceof ApiError && record.error.status === 410);
  const live = useRecordDoc({
    recordId: id,
    epoch: deleted ? null : (record.data?.draftEpoch ?? null),
    user: user === null ? null : { id: user.id, displayName: user.display_name },
  });
  const jsonld = record.data?.jsonld;
  const { known, settled } = useRecognisedConcepts();
  /**
   * The installation's label language, as the server sent it with this record (Step 1.19a); not
   * before `known` is there, without which a label may be another than the server's.
   */
  const labelLanguage = settled ? (record.data?.labelLanguage ?? null) : null;
  const recordClass = typeof jsonld?.type === "string" ? jsonld.type : null;
  const recordUri = typeof jsonld?.id === "string" ? jsonld.id : "";
  const profile = useProfile(recordClass);
  const profileClasses = useProfileClasses();
  const bundle = useVocabBundle();
  const refLabels = useMemo(() => collectReferenceLabels(jsonld ?? null), [jsonld]);
  const [inspecting, setInspecting] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [announcement, setAnnouncement] = useState("");
  const [published, setPublished] = useState<PublishResult | null>(null);
  /** The epoch this page ended itself (publish, discard): its 4409 is expected. */
  const [endingEpoch, setEndingEpoch] = useState<number | null>(null);
  const [focusRequest, setFocusRequest] = useState<SlotFocusRequest | null>(null);
  const [backlinksOpen, setBacklinksOpen] = useState(false);
  const [backlinksReload, setBacklinksReload] = useState(0);
  const [provenanceOpen, setProvenanceOpen] = useState(false);
  const [refusal, setRefusal] = useState<string | null>(null);
  const [superseded, setSuperseded] = useState(false);
  const [commentAnchor, setCommentAnchor] = useState<PendingAnchor | null>(null);
  // The tools above the form start closed, as one bar (issue #392); each opens under it.
  const [openTools, setOpenTools] = useState<ReadonlySet<ToolId>>(NO_TOOLS);
  const showTool = useCallback((tool: ToolId) => {
    setOpenTools((open) => (open.has(tool) ? open : new Set([...open, tool])));
  }, []);
  const toggleTool = useCallback((tool: string) => {
    setOpenTools((open) => {
      const next = new Set(open);
      if (!next.delete(tool as ToolId)) {
        next.add(tool as ToolId);
      }
      return next;
    });
  }, []);
  const [findings, setFindings] = useState({ violations: 0, warnings: 0 });
  const [droppedUrl, setDroppedUrl] = useState<{ url: string; nonce: number } | null>(null);
  const dropUrl = useCallback(
    (url: string) => {
      setDroppedUrl((previous) => ({ url, nonce: (previous?.nonce ?? 0) + 1 }));
      showTool("add");
    },
    [showTool],
  );
  const anchors = useMemo<CommentAnchors>(
    () => ({
      // A comment on a field is written in the comments, so they are shown.
      start: (anchorIri, name) => {
        setCommentAnchor({ anchorIri, name });
        showTool("context");
      },
    }),
    [showTool],
  );
  const refusalRef = useRef<HTMLParagraphElement>(null);
  const publishButton = useRef<HTMLButtonElement>(null);
  const fields = useRef<HTMLElement>(null);
  const ids = useId();
  const mayEdit = can("edit_draft");
  const mayPublish = can("publish");
  const mayDelete = can("delete");
  const mayUnmerge = can("unmerge");
  const revisions = useRevisions(id);
  /** Published at least once: "Delete record"; a record that never was keeps "Discard draft". */
  const wasPublished = (revisions.data?.length ?? 0) > 0;
  const canEdit = mayEdit && !live.readOnly && live.closeCode === null;
  const usable = live.session !== null && live.synced && live.closeCode === null;
  const epoch = record.data?.draftEpoch ?? null;
  const doc = live.session?.doc ?? null;
  const reverted = revertedFrom(location.state);
  const userId = user?.id ?? null;

  // Opening a record puts it first in the Entity Workbench's Recent tab.
  useEffect(() => {
    const entity = userId === null || jsonld === undefined ? null : entityFromRecord(id, jsonld);
    if (userId !== null && entity !== null) {
      rememberRecent(userId, entity);
    }
  }, [userId, id, jsonld]);

  // A new epoch is loaded: whatever this page ended is over.
  useEffect(() => {
    setEndingEpoch(null);
  }, [epoch]);

  // A link dragged in from outside the window shows where it can be dropped. A drag that began in
  // this page (selected text, a link of the form) is not one to add.
  useEffect(() => {
    if (!canEdit) {
      return undefined;
    }
    let own = false;
    const started = () => {
      own = true;
    };
    const ended = () => {
      own = false;
    };
    const entered = (event: DragEvent) => {
      if (!own && mayCarryUrl(event.dataTransfer)) {
        showTool("add");
      }
    };
    globalThis.addEventListener("dragstart", started);
    globalThis.addEventListener("dragend", ended);
    globalThis.addEventListener("dragenter", entered);
    return () => {
      globalThis.removeEventListener("dragstart", started);
      globalThis.removeEventListener("dragend", ended);
      globalThis.removeEventListener("dragenter", entered);
    };
  }, [canEdit, showTool]);

  const jump = useCallback((slotId: string) => {
    setFocusRequest((previous) => ({ slotId, nonce: (previous?.nonce ?? 0) + 1 }));
  }, []);
  const focus = useMemo<SlotFocus>(
    () => ({
      request: focusRequest,
      done: (nonce) => setFocusRequest((current) => (current?.nonce === nonce ? null : current)),
    }),
    [focusRequest],
  );
  const snapshot = useCallback((): JsonObject => {
    try {
      return doc === null || labelLanguage === null ? {} : projectDraft(doc, labelLanguage, known);
    } catch {
      return {};
    }
  }, [doc, labelLanguage, known]);

  const session = live.session;
  const whenSaved = useCallback(
    () => session?.whenSaved() ?? Promise.reject(new EditsNotSavedError("no live draft")),
    [session],
  );

  // `?focus=<JSON Pointer>`: go to that field once the form can show it (once per pointer).
  const focusPointer = new URLSearchParams(location.search).get(FOCUS_PARAM);
  const focusedPointer = useRef<string | null>(null);
  const profileData = profile.data;
  useEffect(() => {
    if (
      focusPointer === null ||
      focusedPointer.current === focusPointer ||
      profileData === undefined ||
      !live.synced
    ) {
      return;
    }
    focusedPointer.current = focusPointer;
    const slot = slotForSteps(profileData, pointerSteps(snapshot(), focusPointer));
    if (slot !== null) {
      jump(slot.id);
    }
  }, [focusPointer, profileData, live.synced, snapshot, jump]);

  useEffect(() => {
    if (refusal !== null) {
      refusalRef.current?.focus();
    }
  }, [refusal]);

  const closePublish = useCallback(() => {
    setPublishing(false);
    publishButton.current?.focus();
  }, []);
  const onPublished = (result: PublishResult) => {
    setEndingEpoch(epoch);
    setPublishing(false);
    setPublished(result);
    setAnnouncement(t("publish.done", { version: result.version }));
    globalThis.open(publicRecordPath(id), "_blank", "noopener");
    void record.refetch();
    void revisions.refetch(); // a first publish makes "Delete record" available
  };
  const onDeleted = (result: DeleteResult) => {
    if (result.tombstone) {
      setDeletedHere(true);
    } else {
      void navigate("/");
    }
  };
  const onReferenced = (message: string) => {
    setRefusal(message);
    showTool("context");
    setBacklinksOpen(true);
    setBacklinksReload((n) => n + 1);
  };
  const onDiscarded = (result: DiscardResult) => {
    if (result.deleted) {
      void navigate("/");
    } else {
      void record.refetch();
    }
  };

  let status: string;
  if (live.closeCode !== null) {
    status = t(
      KNOWN_CLOSE_CODES.has(live.closeCode)
        ? `connection.closed_${String(live.closeCode)}`
        : "connection.closed",
    );
  } else if (live.connected) {
    status = t("connection.connected");
  } else {
    status = t(live.doc === null ? "connection.connecting" : "connection.offline");
  }
  const ending = endingEpoch !== null && endingEpoch === epoch;
  const tools: RecordTool[] = [
    {
      id: "checks",
      label: t("areas.checks"),
      controls: `${ids}-tool-checks`,
      open: openTools.has("checks"),
      // What the checks find is said here while they are closed: nothing is found unseen.
      note: (findings.violations > 0 || findings.warnings > 0) && (
        <span className="flex gap-1.5" data-testid="tool-findings">
          {findings.violations > 0 && (
            <span className={BADGE_DANGER}>
              {t("areas.errors", { count: findings.violations })}
            </span>
          )}
          {findings.warnings > 0 && (
            <span className={BADGE_WARNING}>
              {t("areas.warnings", { count: findings.warnings })}
            </span>
          )}
        </span>
      ),
    },
    ...(mayEdit && canEdit && live.synced
      ? [
          {
            id: "add",
            label: t("introspect.heading"),
            controls: `${ids}-tool-add`,
            open: openTools.has("add"),
          },
        ]
      : []),
    {
      id: "context",
      label: t("areas.context"),
      controls: `${ids}-tool-context`,
      open: openTools.has("context"),
    },
  ];
  const navTargets = useMemo<NavTarget[]>(() => {
    const sections = profile.data?.sections ?? [];
    if (sections.length === 0) {
      return [];
    }
    return [
      { id: "area:tools", label: t("areas.tools"), selector: '[data-testid="record-tools"]' },
      ...sections.map((section) => ({
        id: `section:${section.id}`,
        label: localized(section.label, i18n.language),
        selector: sectionSelector(section.id),
      })),
      ...(recordClass === "HumanMadeObject"
        ? [
            {
              id: "area:provenance",
              label: t("object_provenance.title"),
              selector: '[data-testid="object-provenance"]',
            },
          ]
        : []),
    ];
  }, [profile.data, recordClass, t, i18n.language]);

  return (
    <DropProvider
      doc={doc}
      profile={profile.data ?? null}
      bundle={bundle.bundle}
      origin={live.session?.localOrigin ?? null}
      recordClass={recordClass}
      disabled={!canEdit || !live.synced || deleted}
      onAnnounce={setAnnouncement}
    >
      <div className="flex w-full flex-col gap-6 lg:flex-row lg:items-start lg:justify-between">
        <div className="flex max-w-5xl min-w-0 flex-1 flex-col items-start gap-4">
          <RecordHeading
            id={id}
            jsonld={deleted ? null : (jsonld ?? null)}
            doc={!deleted && live.synced ? doc : null}
            labelLanguage={labelLanguage}
            known={known}
          />
          {!deleted && live.session !== null && (
            <button
              type="button"
              className={`${STANDALONE_LINK} lg:not-focus-visible:sr-only`}
              onClick={() => {
                fields.current?.scrollIntoView({ block: "start" });
                fields.current?.focus({ preventScroll: true });
              }}
            >
              {t("areas.skip_to_fields")}
            </button>
          )}
          <div className="flex flex-wrap items-start gap-2">
            {!deleted && user !== null && <WatchButton id={id} />}
            {!deleted && user !== null && mayEdit && wasPublished && (
              <CreateSimilarButton recordId={id} />
            )}
            {/* Up here, not under the form: nobody scrolls twenty screens to find it. */}
            <Link to={historyPath(id)} className={SECONDARY_BUTTON}>
              {t("page.history_link")}
            </Link>
          </div>
          <div aria-live="polite" aria-atomic="true" className="sr-only" data-testid="announcer">
            {announcement}
          </div>
          {reverted !== null && reverted.draftEpoch === epoch && (
            <p className={MESSAGE_WARNING} data-testid="reverted">
              {t("revert.notice", { version: reverted.version })}
            </p>
          )}
          {published !== null && (
            <p className="text-ink-muted" data-testid="published">
              {t("publish.done", { version: published.version })}{" "}
              <a
                href={publicRecordPath(id)}
                target="_blank"
                rel="noopener noreferrer"
                className={STANDALONE_LINK}
              >
                {t("publish.view", { version: published.version })}
              </a>
            </p>
          )}
          {deleted && (
            <p className={MESSAGE_INFO} data-testid="deleted">
              {t("deleted.notice")}
            </p>
          )}
          {record.isError && !deleted && (
            <p className="text-danger">{errorMessage(record.error) ?? t("page.load_error")}</p>
          )}
          {!deleted && live.session !== null && doc !== null && labelLanguage !== null && (
            <>
              <div className={TOOLBAR} data-sticky-toolbar>
                <div className="flex flex-col gap-1">
                  <p className="text-sm text-ink-muted" data-testid="connection-status">
                    <span
                      aria-hidden="true"
                      className={`me-2 inline-block size-2 rounded-full ${
                        live.connected && live.closeCode === null
                          ? "bg-success"
                          : "border-2 border-warning-line"
                      }`}
                    />
                    {ending ? t("publish.reloading") : status}
                  </p>
                  {live.readOnly && <p className="text-ink-muted">{t("read_only")}</p>}
                  {live.editsPaused && (
                    <p role="status" className={MESSAGE_WARNING} data-testid="edits-paused">
                      {t("maintenance.edits_paused")}
                    </p>
                  )}
                  <PresenceList peers={live.peers} />
                </div>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    className={SECONDARY_BUTTON}
                    onClick={live.undo}
                    disabled={!canEdit || !live.canUndo}
                  >
                    {t("undo")}
                  </button>
                  <button
                    type="button"
                    className={SECONDARY_BUTTON}
                    onClick={live.redo}
                    disabled={!canEdit || !live.canRedo}
                  >
                    {t("redo")}
                  </button>
                  <button
                    type="button"
                    className={SECONDARY_BUTTON}
                    aria-expanded={inspecting}
                    aria-controls={INSPECTOR_ID}
                    onClick={() => setInspecting((open) => !open)}
                  >
                    {t(inspecting ? "raw_inspector.hide" : "raw_inspector.show")}
                  </button>
                  {mayPublish && (
                    <>
                      <button
                        ref={publishButton}
                        type="button"
                        className={PRIMARY_BUTTON}
                        disabled={!usable || ending}
                        onClick={() => setPublishing(true)}
                      >
                        {t("publish.open")}
                      </button>
                      <DiscardButton
                        recordId={id}
                        draftEpoch={epoch}
                        disabled={(!usable && live.closeCode !== CLOSE_UNREADABLE_DRAFT) || ending}
                        onStart={() => setEndingEpoch(epoch)}
                        onDiscarded={onDiscarded}
                        onFailed={() => setEndingEpoch(null)}
                      />
                    </>
                  )}
                  {mayDelete && wasPublished && (
                    <DeleteButton
                      recordId={id}
                      draftEpoch={epoch}
                      disabled={!usable || ending}
                      onStart={() => {
                        setRefusal(null);
                        setEndingEpoch(epoch);
                      }}
                      onDeleted={onDeleted}
                      onReferenced={onReferenced}
                      onSuperseded={() => setSuperseded(true)}
                      onFailed={() => setEndingEpoch(null)}
                    />
                  )}
                  {mayUnmerge && wasPublished && (
                    <UnmergeButton
                      recordId={id}
                      disabled={!usable || ending}
                      onStart={() => setEndingEpoch(epoch)}
                      onUnmerged={() => {
                        void record.refetch(); // the unmerge ended the draft's epoch
                        void revisions.refetch();
                      }}
                      onFailed={() => setEndingEpoch(null)}
                    />
                  )}
                </div>
              </div>
              {refusal !== null && (
                <p
                  ref={refusalRef}
                  tabIndex={-1}
                  className={MESSAGE_ERROR}
                  data-testid="delete-refused"
                >
                  {refusal}
                </p>
              )}
              <RecordToolsBar
                tools={tools}
                onToggle={toggleTool}
                onDropUrl={canEdit && live.synced ? dropUrl : null}
              />
              <div className="@container w-full" hidden={openTools.size === 0}>
                {/* One column while the diagram is open: it needs the width, and its button stays put. */}
                <div className="grid grid-cols-1 gap-4 @3xl:not-has-[[data-testid=diagram-drawer][data-open]]:grid-cols-2">
                  <section
                    id={`${ids}-tool-checks`}
                    hidden={!openTools.has("checks")}
                    aria-labelledby={`${ids}-checks`}
                    className={TOOL_AREA}
                    data-testid="checks-area"
                  >
                    <h2 id={`${ids}-checks`} className={PANEL_HEADING}>
                      {t("areas.checks")}
                    </h2>
                    {mayEdit && (
                      <ReferenceNamesContext.Provider value={refLabels}>
                        <ValidationDrawer
                          recordId={id}
                          recordClass={recordClass}
                          doc={doc}
                          labelLanguage={labelLanguage}
                          known={known}
                          profile={profile.data ?? null}
                          ready={live.synced}
                          onJump={jump}
                          onAnnounce={setAnnouncement}
                          onCounts={setFindings}
                        />
                      </ReferenceNamesContext.Provider>
                    )}
                    <RecordDiagram
                      recordId={id}
                      doc={doc}
                      labelLanguage={labelLanguage}
                      known={known}
                      ready={live.synced}
                      profile={profile.data ?? null}
                      onJump={jump}
                    />
                  </section>
                  {mayEdit && (
                    <UrlDropZone
                      id={`${ids}-tool-add`}
                      hidden={!openTools.has(ADD_TOOL)}
                      incoming={droppedUrl}
                    />
                  )}
                  <section
                    id={`${ids}-tool-context`}
                    hidden={!openTools.has("context")}
                    aria-labelledby={`${ids}-context`}
                    className={`${TOOL_AREA} col-span-full`}
                  >
                    <h2 id={`${ids}-context`} className={PANEL_HEADING}>
                      {t("areas.context")}
                    </h2>
                    <div className="grid grid-cols-1 items-start gap-3 @3xl:grid-cols-2 @3xl:gap-x-8">
                      <BacklinksPanel
                        recordId={id}
                        expanded={backlinksOpen}
                        onToggle={setBacklinksOpen}
                        reloadKey={backlinksReload}
                      />
                      {mayEdit && recordUri !== "" && (
                        <CommentThreads
                          recordId={id}
                          recordUri={recordUri}
                          pending={commentAnchor}
                          onPendingChange={setCommentAnchor}
                          canComment={mayEdit}
                        />
                      )}
                    </div>
                  </section>
                </div>
              </div>
              {inspecting && (
                <RawInspector
                  doc={doc}
                  id={INSPECTOR_ID}
                  labelLanguage={labelLanguage}
                  known={known}
                  origin={canEdit && live.synced ? live.session.localOrigin : null}
                />
              )}
              {profile.isError && (
                <p className="text-danger">
                  {errorMessage(profile.error) ?? t("profile.load_error")}
                </p>
              )}
              {bundle.isError && <p className="text-danger">{t("profile.vocab_error")}</p>}
              <section
                ref={fields}
                tabIndex={-1}
                aria-labelledby={`${ids}-fields`}
                className={SHEET}
                data-testid="entry-fields"
              >
                <h2
                  id={`${ids}-fields`}
                  className="px-4 py-4 font-serif text-2xl leading-snug font-semibold text-ink sm:px-8"
                >
                  {t("areas.fields")}
                </h2>
                {profile.data !== undefined && (
                  <div
                    className="w-full"
                    data-anchor-iri={recordUri === "" ? undefined : recordUri}
                  >
                    <CommentAnchorContext.Provider value={mayEdit ? anchors : null}>
                      <ProfileRenderer
                        profile={profile.data}
                        doc={doc}
                        origin={live.session.localOrigin}
                        disabled={!canEdit || !live.synced}
                        ready={live.synced && (bundle.bundle !== null || bundle.isError)}
                        bundle={bundle.bundle}
                        refLabels={refLabels}
                        focus={focus}
                        profileClasses={profileClasses.data ?? null}
                      />
                    </CommentAnchorContext.Provider>
                  </div>
                )}
                {/* Last on purpose: provenance is rare on objects (ADR-0076). */}
                {recordClass === "HumanMadeObject" && (
                  <ObjectProvenancePanel
                    recordId={id}
                    recordUri={recordUri}
                    label={typeof jsonld?._label === "string" ? jsonld._label : null}
                    expanded={provenanceOpen}
                    onToggle={setProvenanceOpen}
                    mayEdit={mayEdit}
                  />
                )}
              </section>
              {publishing && (
                <ReferenceNamesContext.Provider value={refLabels}>
                  <PublishDialog
                    recordId={id}
                    recordUri={recordUri}
                    profile={profile.data ?? null}
                    snapshot={snapshot}
                    whenSaved={whenSaved}
                    onClose={closePublish}
                    onPublished={onPublished}
                    onJump={(slotId) => {
                      setPublishing(false);
                      jump(slotId);
                    }}
                  />
                </ReferenceNamesContext.Provider>
              )}
            </>
          )}
          {((live.closeCode === CLOSE_STALE_EPOCH && !ending && !publishing && !deleted) ||
            superseded) && <StaleEpochDialog onReload={() => globalThis.location.reload()} />}
          {live.closeCode === CLOSE_UNPROJECTABLE_UPDATE && live.session !== null && (
            <UnprojectableUpdateDialog
              whenLocalCopyDiscarded={() =>
                live.session?.whenLocalCopyDiscarded() ?? Promise.resolve()
              }
              onReload={() => globalThis.location.reload()}
            />
          )}
        </div>
        {/* Beside the form, kept in view: the workbench, then the way about the page. */}
        <div
          className="flex flex-col gap-5 lg:sticky lg:top-4 lg:max-h-[calc(100vh-2rem)] lg:overflow-y-auto lg:[&>section]:static"
          data-testid="editor-aside"
        >
          {userId !== null && mayEdit && !deleted && <EntityWorkbench userId={userId} />}
          {!deleted && live.session !== null && doc !== null && (
            <div className="max-lg:hidden lg:w-44">
              <SectionNav targets={navTargets} />
            </div>
          )}
        </div>
      </div>
    </DropProvider>
  );
}
