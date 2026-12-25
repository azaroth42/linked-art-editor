import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { PANEL_HEADING } from "../app/styles.ts";

/** One place on the editor page the navigation goes to. */
export interface NavTarget {
  /** Unique among the targets; the key of the entry. */
  id: string;
  label: string;
  /** A CSS selector of the element to go to, looked up when it is needed. */
  selector: string;
}

/** The selector of a section of the form (`ProfileSectionView` marks it `data-section`). */
export function sectionSelector(sectionId: string): string {
  return `[data-section="${CSS.escape(sectionId)}"]`;
}

/**
 * How far below the top of the window a section's start still counts as "reached": the height the
 * action bar covers (`scroll-padding-block-start` in `index.css`, 7rem) and a little more, so
 * that the section just gone to is the current one.
 */
const REACHED = 136;

/** The last target whose start is at or above the line, else the first that exists, else none. */
export function currentTarget(
  targets: readonly NavTarget[],
  topOf: (target: NavTarget) => number | null,
  line: number = REACHED,
): string | null {
  let current: string | null = null;
  let first: string | null = null;
  for (const target of targets) {
    const top = topOf(target);
    if (top === null) {
      continue;
    }
    first ??= target.id;
    if (top <= line) {
      current = target.id;
    }
  }
  return current ?? first;
}

function find(target: NavTarget): HTMLElement | null {
  return document.querySelector<HTMLElement>(target.selector);
}

/**
 * Go to a part of the page: scroll it to the top (clear of the action bar: `scroll-padding`) and
 * put the focus on its heading, so that Tab continues from there and a screen reader says where
 * it is. A heading is not in the tab order, so it is made focusable for the purpose.
 */
function goTo(target: NavTarget): void {
  const element = find(target);
  if (element === null) {
    return;
  }
  element.scrollIntoView({ block: "start" });
  const heading = element.querySelector<HTMLElement>("h2, h3") ?? element;
  if (!heading.hasAttribute("tabindex")) {
    heading.setAttribute("tabindex", "-1");
  }
  heading.focus({ preventScroll: true });
}

/**
 * "On this page" (issue #383): the sections of the record's form as a list kept in view beside
 * it, with the one being read marked. A record's form is long (a person with forty names is
 * twenty-five screens), and without this the only way to Classifications or Life was to scroll.
 *
 * The sections are found in the page by their selectors, so this needs nothing from the form but
 * its `data-section` marks. The current one is the last whose start has passed under the action
 * bar; it is worked out again when the page scrolls or changes size (once a frame at most).
 */
export function SectionNav({ targets }: { targets: readonly NavTarget[] }) {
  const { t } = useTranslation("editor");
  const [current, setCurrent] = useState<string | null>(null);

  useEffect(() => {
    let frame: number | null = null;
    const measure = () => {
      frame = null;
      setCurrent(
        currentTarget(targets, (target) => find(target)?.getBoundingClientRect().top ?? null),
      );
    };
    const schedule = () => {
      frame ??= requestAnimationFrame(measure);
    };
    schedule();
    globalThis.addEventListener("scroll", schedule, { passive: true });
    globalThis.addEventListener("resize", schedule);
    return () => {
      globalThis.removeEventListener("scroll", schedule);
      globalThis.removeEventListener("resize", schedule);
      if (frame !== null) {
        cancelAnimationFrame(frame);
      }
    };
  }, [targets]);

  if (targets.length === 0) {
    return null;
  }
  return (
    <nav aria-label={t("section_nav.label")} data-testid="section-nav" className="w-full">
      <p className={`${PANEL_HEADING} mb-1.5 text-sm`} aria-hidden="true">
        {t("section_nav.label")}
      </p>
      <ul className="flex flex-col border-s-2 border-line">
        {targets.map((target) => (
          <li key={target.id}>
            <button
              type="button"
              aria-current={current === target.id ? "location" : undefined}
              className="-ms-0.5 flex min-h-7 w-full items-center border-s-2 border-transparent px-3 py-1 text-start text-sm text-ink-muted hover:border-accent-line hover:text-accent aria-[current]:border-accent aria-[current]:font-semibold aria-[current]:text-accent"
              onClick={() => goTo(target)}
            >
              {target.label}
            </button>
          </li>
        ))}
      </ul>
    </nav>
  );
}
