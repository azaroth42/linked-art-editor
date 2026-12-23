import { type FormEvent, useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useLocation } from "react-router";

import {
  type CommentThread,
  MAX_COMMENT_LENGTH,
  type MentionUser,
  useAddComment,
  useCreateThread,
  useResolveThread,
  useThreads,
} from "../api/hooks/collab.ts";
import { useUserNames } from "../api/hooks/users.ts";
import { CARD, PANEL_HEADING, PRIMARY_BUTTON, SECONDARY_BUTTON } from "../app/styles.ts";
import { useErrorMessage } from "../app/useErrorMessage.ts";
import { useFormatters } from "../i18n/useFormatters.ts";
import { MentionPicker } from "./MentionPicker.tsx";
import { TEXTAREA } from "../widgets/styles.ts";

/** Where a new thread goes: the record (`anchorIri` = its URI) or one of its nodes. */
export interface PendingAnchor {
  anchorIri: string;
  /** What the anchor is called on the page, e.g. "Dimensions 1". */
  name: string;
}

interface CommentFormProps {
  label: string;
  submitLabel: string;
  pending: boolean;
  error: string | null;
  /** Focus the text field when the form appears (a thread just started). */
  focusOnMount?: boolean;
  onSubmit: (body: string, mentions: string[]) => Promise<unknown>;
  onCancel?: () => void;
}

/** A comment's text and the people it mentions. */
function CommentForm({
  label,
  submitLabel,
  pending,
  error,
  focusOnMount = false,
  onSubmit,
  onCancel,
}: CommentFormProps) {
  const { t } = useTranslation("editor");
  const id = useId();
  const area = useRef<HTMLTextAreaElement>(null);
  const [body, setBody] = useState("");
  const [mentions, setMentions] = useState<MentionUser[]>([]);
  useEffect(() => {
    if (focusOnMount) {
      area.current?.focus();
    }
  }, [focusOnMount]);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (body.trim() === "") {
      return;
    }
    void onSubmit(
      body,
      mentions.map((person) => person.id),
    ).then(
      () => {
        setBody("");
        setMentions([]);
      },
      () => undefined, // the caller shows the error; the text stays for another try
    );
  };
  return (
    <form onSubmit={submit} className="flex flex-col gap-2">
      <label htmlFor={id} className="text-sm font-medium text-ink">
        {label}
      </label>
      <textarea
        id={id}
        ref={area}
        className={TEXTAREA}
        value={body}
        maxLength={MAX_COMMENT_LENGTH}
        disabled={pending}
        onChange={(event) => setBody(event.target.value)}
      />
      <MentionPicker value={mentions} onChange={setMentions} disabled={pending} />
      {error !== null && (
        <p role="alert" className="text-danger">
          {error}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <button type="submit" className={PRIMARY_BUTTON} disabled={pending || body.trim() === ""}>
          {submitLabel}
        </button>
        {onCancel !== undefined && (
          <button type="button" className={SECONDARY_BUTTON} onClick={onCancel}>
            {t("comments.cancel")}
          </button>
        )}
      </div>
    </form>
  );
}

/** Scroll to the form entry a thread is anchored to and focus its first control. */
function showAnchor(anchorIri: string): void {
  const entry = document.querySelector(`[data-anchor-iri="${CSS.escape(anchorIri)}"]`);
  if (entry instanceof HTMLElement) {
    entry.scrollIntoView({ block: "center" });
    entry.querySelector<HTMLElement>("input, select, textarea, button")?.focus();
  }
}

interface ThreadProps {
  thread: CommentThread;
  recordId: string;
  recordUri: string;
  names: Readonly<Record<string, string | null>>;
  canComment: boolean;
}

function Thread({ thread, recordId, recordUri, names, canComment }: ThreadProps) {
  const { t } = useTranslation(["editor", "errors"]);
  const errorMessage = useErrorMessage();
  const { formatRelative } = useFormatters();
  const headingId = useId();
  const reply = useAddComment(recordId, thread.id);
  const resolve = useResolveThread(recordId, thread.id);
  const open = thread.status === "open";
  const person = (id: string | null) =>
    id === null ? t("editor:comments.someone") : (names[id] ?? t("editor:comments.someone"));
  const failure = reply.error ?? resolve.error;
  return (
    <article
      id={`thread-${thread.id}`}
      tabIndex={-1}
      aria-labelledby={headingId}
      data-thread-anchor={thread.anchor_iri}
      data-thread-status={thread.status}
      className="flex flex-col gap-2 rounded-control border border-line bg-sunken p-3"
    >
      <h3 id={headingId} className="font-semibold text-ink">
        {thread.anchor_iri === recordUri
          ? t("editor:comments.on_record")
          : t("editor:comments.on_node")}
        {" · "}
        {t(open ? "editor:comments.open" : "editor:comments.resolved")}
      </h3>
      {thread.anchor_iri !== recordUri && (
        <div>
          <button
            type="button"
            className={SECONDARY_BUTTON}
            onClick={() => showAnchor(thread.anchor_iri)}
          >
            {t("editor:comments.show_anchor")}
          </button>
        </div>
      )}
      <ol className="flex flex-col gap-2">
        {thread.comments.map((comment) => (
          <li key={comment.id} className="rounded bg-sunken px-2 py-1">
            <p className="text-sm text-ink-muted">
              {t("editor:comments.byline", {
                author: person(comment.author_id),
                when: formatRelative(comment.created_at),
              })}
            </p>
            <p className="whitespace-pre-wrap text-ink">{comment.body}</p>
            {comment.mentions.length > 0 && (
              <p className="text-sm text-ink-muted">
                {comment.mentions.map((id) => `@${person(id)}`).join(" ")}
              </p>
            )}
          </li>
        ))}
      </ol>
      {!open && (
        <p className="text-sm text-ink-muted">
          {t("editor:comments.resolved_by", { name: person(thread.resolved_by) })}
        </p>
      )}
      {failure !== null && (
        <p role="alert" className="text-danger">
          {errorMessage(failure) ?? t("editor:comments.failed")}
        </p>
      )}
      {open && canComment && (
        <>
          <CommentForm
            label={t("editor:comments.reply")}
            submitLabel={t("editor:comments.send_reply")}
            pending={reply.isPending}
            error={null}
            onSubmit={(body, mentions) => reply.mutateAsync({ body, mentions })}
          />
          <div>
            <button
              type="button"
              className={SECONDARY_BUTTON}
              disabled={resolve.isPending}
              onClick={() => resolve.mutate()}
            >
              {t("editor:comments.resolve")}
            </button>
          </div>
        </>
      )}
    </article>
  );
}

interface CommentThreadsProps {
  recordId: string;
  recordUri: string;
  /** The anchor a new thread is being written for, or `null`. */
  pending: PendingAnchor | null;
  onPendingChange: (anchor: PendingAnchor | null) => void;
  canComment: boolean;
}

/**
 * The record's comment threads (Step 2.9; spec §4 "Anchored Discussions"). A thread is anchored
 * to the record or to one of its nodes: an entry that renders `data-anchor-iri` (a Dimension)
 * has a "Comment on …" button that opens the new-thread form here. Each thread lists its
 * comments, takes replies while open and can be resolved; a resolved thread takes none.
 * Mentions are picked from the people who may edit drafts and notify them. `#thread-<id>` in the
 * URL (a notification's link) moves the focus to that thread once loaded.
 */
export function CommentThreads({
  recordId,
  recordUri,
  pending,
  onPendingChange,
  canComment,
}: CommentThreadsProps) {
  const { t } = useTranslation(["editor", "errors"]);
  const errorMessage = useErrorMessage();
  const headingId = useId();
  const location = useLocation();
  const threads = useThreads(recordId);
  const create = useCreateThread(recordId);
  const list = threads.data ?? [];
  const names = useUserNames(
    list.flatMap((thread) => [
      ...thread.comments.flatMap((comment) => [comment.author_id, ...comment.mentions]),
      ...(thread.resolved_by === null ? [] : [thread.resolved_by]),
    ]),
  );

  const loaded = threads.isSuccess;
  useEffect(() => {
    if (loaded && location.hash.startsWith("#thread-")) {
      document.getElementById(location.hash.slice(1))?.focus();
    }
  }, [loaded, location.hash]);

  return (
    <section
      aria-labelledby={headingId}
      className={`${CARD} flex w-full flex-col gap-3`}
      data-comments
    >
      <h2 id={headingId} className={PANEL_HEADING}>
        {t("editor:comments.heading")}
      </h2>
      {canComment && pending === null && (
        <div>
          <button
            type="button"
            className={SECONDARY_BUTTON}
            onClick={() =>
              onPendingChange({ anchorIri: recordUri, name: t("editor:comments.the_record") })
            }
          >
            {t("editor:comments.comment_on_record")}
          </button>
        </div>
      )}
      {canComment && pending !== null && (
        <div
          className="rounded-control border border-accent-line bg-accent-tint p-3"
          data-testid="new-thread"
        >
          <CommentForm
            label={t("editor:comments.new_on", { name: pending.name })}
            submitLabel={t("editor:comments.start")}
            pending={create.isPending}
            error={
              create.error === null
                ? null
                : (errorMessage(create.error) ?? t("editor:comments.failed"))
            }
            focusOnMount
            onSubmit={(body, mentions) =>
              create
                .mutateAsync({ anchorIri: pending.anchorIri, body, mentions })
                .then(() => onPendingChange(null))
            }
            onCancel={() => onPendingChange(null)}
          />
        </div>
      )}
      {threads.isError && (
        <p className="text-danger">
          {errorMessage(threads.error) ?? t("editor:comments.load_error")}
        </p>
      )}
      {loaded && list.length === 0 && <p className="text-ink-muted">{t("editor:comments.none")}</p>}
      {list.map((thread) => (
        <Thread
          key={thread.id}
          thread={thread}
          recordId={recordId}
          recordUri={recordUri}
          names={names.data ?? {}}
          canComment={canComment}
        />
      ))}
    </section>
  );
}
