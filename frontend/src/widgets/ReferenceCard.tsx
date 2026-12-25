import { type MouseEvent, type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import { useLanguageOrder } from "../app/useLanguageOrder.ts";
import { BADGE_NEUTRAL, RECORD_ADDRESS, STANDALONE_LINK } from "../app/styles.ts";
import { useAuth } from "../app/useAuth.ts";
import { editorPath, publicRecordPath } from "../editor/links.ts";
import { useFormatters } from "../i18n/useFormatters.ts";
import { useWidgetEnv } from "./environment.ts";
import { HELP, SMALL_BUTTON } from "./styles.ts";
import { httpUrl } from "./urls.ts";
import { type EntityCard, useEntityCard } from "./useEntityCard.ts";
import { findTerm, termLabel } from "./vocab.ts";

/** Classes whose `context` is the thing they are in; a concept's is the broader concept. */
const PLACE = "Place";
const PERSON = "Person";

/** Several types are listed with commas alone. */
const TYPE_LIST: Intl.ListFormatOptions = { type: "unit" };

function Row({ term, children }: { term: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-xs font-medium text-ink-muted">{term}</dt>
      <dd className="wrap-anywhere">{children}</dd>
    </div>
  );
}

function CardLink({ href, children }: { href: string; children: ReactNode }) {
  const { t } = useTranslation("editor");
  return (
    <a href={href} target="_blank" rel="noopener noreferrer" className={STANDALONE_LINK}>
      {children}
      <span className="sr-only"> {t("widgets.reference.new_tab")}</span>
    </a>
  );
}

/**
 * The core details of a referenced entity: name, class, types, what tells it apart (life dates,
 * the place or concept it is under), identifiers, a description, a small image, its address and
 * where it is from; its records in the AAT, ULAN, TGN, LCSH and LCNAF; then the way to the whole of
 * it. A record here has a link to its public page, once it is published, and, for those who may
 * edit, a button that opens the editor (which starts a draft); anything else opens at its own
 * address (once: a term of an authority is already among those records). All of them open in a new
 * tab, so that the form stays where it is.
 */
export function ReferenceCard({ uri, name }: { uri: string; name: string }) {
  const { t } = useTranslation("editor");
  const card = useEntityCard(uri);
  const failed = card.isError && !card.isFetching;
  const retry = (event: MouseEvent<HTMLButtonElement>) => {
    // The button goes away: the focus stays in the card.
    event.currentTarget.closest<HTMLElement>('[role="dialog"]')?.focus();
    void card.refetch();
  };
  if (card.data !== undefined) {
    return <Details card={card.data} asked={uri} name={name} />;
  }
  return (
    <>
      <p className="font-serif text-lg wrap-anywhere">{name}</p>
      <p role="status" className={HELP}>
        {failed ? t("widgets.card.failed") : t("widgets.card.loading")}
      </p>
      {failed && (
        <button type="button" className={SMALL_BUTTON} onClick={retry}>
          {t("widgets.card.retry")}
        </button>
      )}
    </>
  );
}

function Details({ card, asked, name }: { card: EntityCard; asked: string; name: string }) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const { can } = useAuth();
  const order = useLanguageOrder();
  const { formatList } = useFormatters();
  const [imageFailed, setImageFailed] = useState(false);
  const conceptName = (concept: { uri: string | null; label: string | null }): string => {
    const term = concept.uri === null ? null : findTerm(env.bundle, concept.uri);
    return concept.label ?? (term === null ? (concept.uri ?? "") : termLabel(term, order));
  };
  const source = card.source ?? "";
  const origin =
    card.kind === "authority"
      ? t(`widgets.entity_ref.source.${source}`, { defaultValue: source })
      : t(`widgets.card.origin.${card.kind}`);
  const contextTerm = card.type === PERSON ? "dates" : card.type === PLACE ? "part_of" : "broader";
  const types = (card.classifications ?? []).map(conceptName).filter((type) => type !== "");
  const identifiers = card.identifiers ?? [];
  const image = card.image ?? null;
  const recordId = card.record_id ?? null;
  const title = card.label ?? name;
  /** A record that was never published has no public page. */
  const viewable = card.kind === "record" && recordId !== null;
  const editable = recordId !== null && can("edit_draft");
  // The server gives only addresses in the five authorities; nothing else becomes a link here.
  const equivalents = (card.equivalents ?? []).filter(({ uri }) => httpUrl(uri) !== null);
  const outside =
    recordId === null &&
    card.kind !== "deleted" &&
    httpUrl(card.uri) !== null &&
    !equivalents.some(({ uri }) => uri === card.uri);

  return (
    <>
      <div className="flex items-start gap-3">
        <div className="flex min-w-0 grow flex-col items-start gap-1">
          <p className="font-serif text-lg leading-snug wrap-anywhere">{title}</p>
          <div className="flex flex-wrap gap-1.5">
            {typeof card.type === "string" && (
              <span className={BADGE_NEUTRAL}>
                {t(`classes.${card.type}`, { defaultValue: card.type })}
              </span>
            )}
            <span className={BADGE_NEUTRAL}>{origin}</span>
          </div>
        </div>
        {image !== null && !imageFailed && (
          // Decorative: the card already names what it shows.
          <img
            src={image}
            alt=""
            referrerPolicy="no-referrer"
            className="max-h-24 max-w-24 rounded-control border border-line"
            onError={() => setImageFailed(true)}
          />
        )}
      </div>
      {card.kind === "unknown" && <p className={HELP}>{t("widgets.card.unknown_help")}</p>}
      {card.kind === "draft" && <p className={HELP}>{t("widgets.card.draft_help")}</p>}
      {card.kind === "deleted" && <p className={HELP}>{t("widgets.card.deleted_help")}</p>}
      {card.uri !== asked && <p className={HELP}>{t("widgets.card.moved")}</p>}
      {typeof card.description === "string" && <p>{card.description}</p>}
      <dl className="flex flex-col gap-1.5">
        {typeof card.context === "string" && (
          <Row term={t(`widgets.card.${contextTerm}`)}>{card.context}</Row>
        )}
        {types.length > 0 && (
          <Row term={t("widgets.card.types", { count: types.length })}>
            {formatList(types, TYPE_LIST)}
          </Row>
        )}
        {identifiers.map((identifier, index) => {
          const kind = identifier.type === null ? "" : conceptName(identifier.type);
          return (
            <Row key={index} term={kind === "" ? t("widgets.card.identifier") : kind}>
              {identifier.content}
            </Row>
          );
        })}
        {equivalents.length > 0 && (
          <Row term={t("widgets.card.equivalents")}>
            <span className="flex flex-wrap gap-x-4">
              {equivalents.map(({ authority, identifier, uri }) => (
                <CardLink key={uri} href={uri}>
                  {t(`widgets.card.authority.${authority}`, { id: identifier })}
                </CardLink>
              ))}
            </span>
          </Row>
        )}
        <Row term={t("widgets.card.address")}>
          <span className={`${RECORD_ADDRESS} whitespace-normal`}>{card.uri}</span>
        </Row>
      </dl>
      {(viewable || editable || outside) && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-line pt-2.5">
          {viewable && (
            <a
              href={publicRecordPath(recordId)}
              target="_blank"
              rel="noopener noreferrer"
              aria-label={t("widgets.card.view_record_name", { name: title })}
              className={STANDALONE_LINK}
            >
              {t("widgets.card.view_record")}
            </a>
          )}
          {editable && (
            // It goes to another page, so it is a link; it looks like a button because it is an act.
            <a
              href={editorPath(recordId)}
              target="_blank"
              rel="noopener noreferrer"
              aria-label={t("widgets.card.edit_name", { name: title })}
              className={SMALL_BUTTON}
            >
              {t("widgets.card.edit")}
            </a>
          )}
          {outside && <CardLink href={card.uri}>{t("widgets.card.open_address")}</CardLink>}
        </div>
      )}
    </>
  );
}
