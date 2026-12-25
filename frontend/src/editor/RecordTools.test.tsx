import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Suspense } from "react";
import { I18nextProvider } from "react-i18next";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { createI18n, DEFAULT_LANGUAGE } from "../i18n/index.ts";
import { stubLocaleFetch } from "../i18n/testing.ts";
import { type RecordTool, RecordToolsBar } from "./RecordTools.tsx";

const TOOLS: RecordTool[] = [
  {
    id: "checks",
    label: "Checks and diagram",
    controls: "area-checks",
    open: false,
    note: "2 errors",
  },
  { id: "add", label: "Add from a web address", controls: "area-add", open: true },
];

beforeEach(stubLocaleFetch);
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function renderBar(onDropUrl: ((url: string) => void) | null = null) {
  const onToggle = vi.fn();
  render(
    <I18nextProvider i18n={createI18n(DEFAULT_LANGUAGE)}>
      <Suspense fallback={null}>
        <RecordToolsBar tools={TOOLS} onToggle={onToggle} onDropUrl={onDropUrl} />
      </Suspense>
    </I18nextProvider>,
  );
  return { onToggle };
}

function transfer(data: Record<string, string>) {
  return { types: Object.keys(data), getData: (type: string) => data[type] ?? "", dropEffect: "" };
}

describe("RecordToolsBar", () => {
  it("is a group of buttons that say whether their area is open, and what it has to say", async () => {
    const user = userEvent.setup();
    const { onToggle } = renderBar();
    const bar = await screen.findByRole("group", { name: "Tools" });
    const [checks, add] = [...bar.querySelectorAll("button")];
    expect(checks?.textContent).toBe("Checks and diagram2 errors");
    expect(checks?.getAttribute("aria-expanded")).toBe("false");
    expect(checks?.getAttribute("aria-controls")).toBe("area-checks");
    expect(add?.getAttribute("aria-expanded")).toBe("true");
    await user.click(screen.getByRole("button", { name: /Checks and diagram/ }));
    expect(onToggle).toHaveBeenCalledWith("checks");
  });

  it("takes a web address dropped on it", async () => {
    const onDropUrl = vi.fn();
    renderBar(onDropUrl);
    const bar = await screen.findByRole("group", { name: "Tools" });
    const link = "https://example.org/image.jpg";
    const dataTransfer = transfer({ "text/uri-list": link, "text/plain": link });
    // The drop is allowed (the default is prevented) only for what may carry an address.
    expect(fireEvent.dragOver(bar, { dataTransfer })).toBe(false);
    fireEvent.drop(bar, { dataTransfer });
    expect(onDropUrl).toHaveBeenCalledWith(link);
    fireEvent.drop(bar, { dataTransfer: transfer({ "text/plain": "not an address" }) });
    expect(onDropUrl).toHaveBeenCalledTimes(1);
  });

  it("is no drop target without a way to add", async () => {
    renderBar(null);
    const bar = await screen.findByRole("group", { name: "Tools" });
    const link = "https://example.org/image.jpg";
    expect(fireEvent.dragOver(bar, { dataTransfer: transfer({ "text/uri-list": link }) })).toBe(
      true,
    );
  });
});
