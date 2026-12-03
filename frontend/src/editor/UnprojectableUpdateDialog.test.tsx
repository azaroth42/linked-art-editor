import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { Suspense } from "react";
import { I18nextProvider } from "react-i18next";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch } from "../api/testing.ts";
import { createI18n, DEFAULT_LANGUAGE } from "../i18n/index.ts";
import { DISCARD_WAIT_MS, UnprojectableUpdateDialog } from "./UnprojectableUpdateDialog.tsx";

const TITLE = "Your last change could not be saved";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

async function renderDialog(whenLocalCopyDiscarded: () => Promise<void>) {
  stubFetch({});
  const onReload = vi.fn();
  const i18n = createI18n(DEFAULT_LANGUAGE);
  render(
    <I18nextProvider i18n={i18n}>
      <Suspense fallback={null}>
        <UnprojectableUpdateDialog
          whenLocalCopyDiscarded={whenLocalCopyDiscarded}
          onReload={onReload}
        />
      </Suspense>
    </I18nextProvider>,
  );
  const dialog = await screen.findByRole("dialog", { name: TITLE });
  return { dialog, onReload };
}

describe("UnprojectableUpdateDialog", () => {
  it("blocks the editor and reloads after the local copy is discarded", async () => {
    let discard: () => void = () => undefined;
    const discarded = new Promise<void>((resolve) => {
      discard = resolve;
    });
    const whenLocalCopyDiscarded = vi.fn(() => discarded);
    const { dialog, onReload } = await renderDialog(whenLocalCopyDiscarded);

    // Labelled for assistive technology: its title names it, its body describes it.
    expect(dialog).toHaveProperty("open", true);
    const describedBy = dialog.getAttribute("aria-describedby") ?? "";
    expect(document.getElementById(describedBy)?.textContent).toMatch(
      /refused a change from this browser/,
    );
    // Escape does not close it.
    fireEvent(dialog, new Event("cancel", { cancelable: true }));
    fireEvent.keyDown(dialog, { key: "Escape" });
    expect(screen.getByRole("dialog", { name: TITLE })).toHaveProperty("open", true);

    const reload = screen.getByRole("button", { name: "Reload" });
    fireEvent.click(reload);
    expect(whenLocalCopyDiscarded).toHaveBeenCalledOnce();
    expect(reload).toHaveProperty("disabled", true);
    await act(async () => {
      await Promise.resolve();
    });
    expect(onReload).not.toHaveBeenCalled();
    await act(async () => {
      discard();
      await discarded;
    });
    expect(onReload).toHaveBeenCalledOnce();
  });

  it("reloads after 3 s if the local copy cannot be discarded", async () => {
    const never = new Promise<void>(() => undefined);
    const { onReload } = await renderDialog(() => never);
    vi.useFakeTimers();
    fireEvent.click(screen.getByRole("button", { name: "Reload" }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(DISCARD_WAIT_MS - 1);
    });
    expect(onReload).not.toHaveBeenCalled();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(onReload).toHaveBeenCalledOnce();
    expect(DISCARD_WAIT_MS).toBe(3000);
  });

  it("reloads even if discarding the local copy fails", async () => {
    const { onReload } = await renderDialog(() => Promise.reject(new Error("blocked")));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Reload" }));
      await Promise.resolve();
    });
    await vi.waitFor(() => expect(onReload).toHaveBeenCalledOnce());
  });
});
