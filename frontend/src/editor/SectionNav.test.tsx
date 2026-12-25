import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { Suspense } from "react";
import userEvent from "@testing-library/user-event";
import { I18nextProvider } from "react-i18next";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createI18n, DEFAULT_LANGUAGE } from "../i18n/index.ts";
import { stubLocaleFetch } from "../i18n/testing.ts";
import { currentTarget, type NavTarget, SectionNav, sectionSelector } from "./SectionNav.tsx";

const TARGETS: NavTarget[] = [
  { id: "names", label: "Names and Identifiers", selector: sectionSelector("names") },
  { id: "statements", label: "Statements", selector: sectionSelector("statements") },
  { id: "life", label: "Life", selector: sectionSelector("life") },
];

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("currentTarget", () => {
  const at = (tops: Record<string, number | null>) => (target: NavTarget) =>
    tops[target.id] ?? null;

  it("is the last section whose start has passed under the action bar", () => {
    expect(currentTarget(TARGETS, at({ names: -900, statements: 40, life: 700 }), 136)).toBe(
      "statements",
    );
    expect(currentTarget(TARGETS, at({ names: -900, statements: -300, life: 136 }), 136)).toBe(
      "life",
    );
  });

  it("is the first section while none has been reached, at the top of the page", () => {
    expect(currentTarget(TARGETS, at({ names: 800, statements: 1500, life: 2200 }), 136)).toBe(
      "names",
    );
  });

  it("leaves out what is not on the page", () => {
    expect(currentTarget(TARGETS, at({ names: null, statements: 900, life: null }), 136)).toBe(
      "statements",
    );
    expect(currentTarget(TARGETS, at({}), 136)).toBeNull();
    expect(currentTarget([], at({}), 136)).toBeNull();
  });
});

/** A form of three sections whose places on the page the test decides. */
function renderNav(tops: Record<string, number>) {
  // What waits for the next frame runs as soon as the caller has finished.
  vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
    queueMicrotask(() => {
      callback(0);
    });
    return 1;
  });
  vi.stubGlobal("cancelAnimationFrame", () => undefined);
  stubLocaleFetch();
  const scrolled = vi.fn();
  render(
    <I18nextProvider i18n={createI18n(DEFAULT_LANGUAGE)}>
      <Suspense fallback={null}>
        <SectionNav targets={TARGETS} />
      </Suspense>
      {TARGETS.map((target) => (
        <section
          key={target.id}
          data-section={target.id}
          ref={(element) => {
            if (element !== null) {
              element.scrollIntoView = scrolled;
              element.getBoundingClientRect = () => ({ top: tops[target.id] ?? 0 }) as DOMRect;
            }
          }}
        >
          <h3>{target.label}</h3>
          <input aria-label={`A field of ${target.label}`} />
        </section>
      ))}
    </I18nextProvider>,
  );
  return { scrolled };
}

describe("SectionNav", () => {
  it("lists the sections and marks the one being read", async () => {
    const tops = { names: -1200, statements: 20, life: 900 };
    renderNav(tops);
    const nav = await screen.findByRole("navigation", { name: "On this page" });
    const buttons = [...nav.querySelectorAll("button")];
    expect(buttons.map((button) => button.textContent)).toEqual([
      "Names and Identifiers",
      "Statements",
      "Life",
    ]);
    await waitFor(() => {
      expect(buttons.map((button) => button.getAttribute("aria-current"))).toEqual([
        null,
        "location",
        null,
      ]);
    });
    // The page scrolls on: Life passes under the bar.
    tops.statements = -700;
    tops.life = 100;
    act(() => {
      globalThis.dispatchEvent(new Event("scroll"));
    });
    await waitFor(() => {
      expect(buttons.map((button) => button.getAttribute("aria-current"))).toEqual([
        null,
        null,
        "location",
      ]);
    });
  });

  it("goes to a section: scrolls it to the top and puts the focus on its heading", async () => {
    const user = userEvent.setup();
    const { scrolled } = renderNav({ names: 0, statements: 600, life: 1200 });
    await user.click(await screen.findByRole("button", { name: "Life" }));
    expect(scrolled).toHaveBeenCalledWith({ block: "start" });
    const heading = screen.getByRole("heading", { name: "Life" });
    expect(document.activeElement).toBe(heading);
    // Tab continues with the section's first field, not from the list.
    await user.tab();
    expect(document.activeElement).toBe(screen.getByRole("textbox", { name: "A field of Life" }));
  });

  it("is not there without sections", () => {
    stubLocaleFetch();
    render(
      <I18nextProvider i18n={createI18n(DEFAULT_LANGUAGE)}>
        <SectionNav targets={[]} />
      </I18nextProvider>,
    );
    expect(screen.queryByRole("navigation")).toBeNull();
  });
});
