import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { SECONDARY_BUTTON } from "../app/styles.ts";
import { globalVault } from "../reader/canvasPanel.ts";
import {
  clampRegion,
  regionContentState,
  resolveCanvas,
  type ShownCanvas,
} from "../reader/viewer.ts";
import type { CanvasPanelElement, ContentStateSelectionEvent } from "./canvasPanelElements.ts";
import { useLanguage } from "./environment.ts";
import { IMAGE_API_ID, imageRegionUrl, type ViewerFragment, xywhOf } from "./iiifSource.ts";
import { ERROR, FIELD, HELP, INPUT, LABEL, ROW, SMALL_BUTTON } from "./styles.ts";

interface IIIFViewerProps {
  /** A IIIF Presentation Manifest (its first Canvas is shown). */
  manifestId: string | null;
  /** A IIIF Image API service (its base URL, without `/info.json`). */
  imageService: string | null;
  /** The accessible name of the viewer, e.g. "Images 1". */
  name: string;
  /** Add a region or time segment to the record as a new image; `null`: read-only. */
  onAddFragment: ((fragment: ViewerFragment) => void) | null;
}

const VIEWER_HEIGHT = "360";
/** The viewer takes the arrow keys and + / − / 0 (zoom and pan) while focused. */
const VIEWER_ROLE = "application";
const SEGMENT_KEYS = ["start", "end"] as const;
type Box = { x: number; y: number; width: number; height: number };
type BoxFields = Record<keyof Box, string>;
const EMPTY_BOX: BoxFields = { x: "", y: "", width: "", height: "" };
const BOX_KEYS: (keyof Box)[] = ["x", "y", "width", "height"];

/** The bundle once per page; it defines `<canvas-panel>` and its vault. */
let bundle: Promise<void> | null = null;
function loadCanvasPanel(): Promise<void> {
  bundle ??= import("@digirati/canvas-panel-web-components").then(async () => {
    await customElements.whenDefined("canvas-panel");
  });
  return bundle;
}

function numbersOf(fields: BoxFields): Box | null {
  const values = BOX_KEYS.map((key) => Number(fields[key]));
  if (
    BOX_KEYS.some((key) => fields[key].trim() === "") ||
    values.some((n) => !Number.isFinite(n))
  ) {
    return null;
  }
  const [x = 0, y = 0, width = 0, height = 0] = values;
  return { x, y, width, height };
}

function fieldsOf(box: Box): BoxFields {
  return {
    x: String(box.x),
    y: String(box.y),
    width: String(box.width),
    height: String(box.height),
  };
}

/**
 * The IIIF viewer (Step 2.12): Canvas Panel 1.0.74, the only viewer (ADR-0012), loaded when first
 * shown, with the rules of `docs/spikes/S5-canvas-panel.md` section 8: kebab-case attributes, a
 * `height` attribute and `overflow: hidden`, `tabindex="0"` (keyboard zoom and pan), the current
 * Canvas from the host's own state, and every region rounded and clamped to whole pixels inside
 * the Canvas before it is used.
 *
 * Region selection writes a new image of the record (`onAddFragment`): an Image API region URL
 * when the Canvas is an image service, else the Canvas with a Media Fragment `#xywh=x,y,w,h`
 * (the selector of a IIIF `SpecificResource`). Canvas Panel draws regions with the mouse only, so
 * the region also has numeric x/y/width/height fields and "Use current view" (zoom and pan with
 * the keyboard, then take the view): the keyboard and single-pointer equivalents (WCAG 2.2 SC
 * 2.5.7). For Sound and Video Canvases, which Canvas Panel plays without controls, the viewer
 * draws its own: play/pause, mute, the time, "Go to" a second, and a time segment (`#t=start,end`).
 */
export function IIIFViewer({ manifestId, imageService, name, onAddFragment }: IIIFViewerProps) {
  const { t } = useTranslation("editor");
  const language = useLanguage();
  const panel = useRef<CanvasPanelElement | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [failed, setFailed] = useState(false);
  const [shown, setShown] = useState<ShownCanvas | null>(null);
  const [box, setBox] = useState<BoxFields>(EMPTY_BOX);
  const [boxError, setBoxError] = useState(false);
  const [drawing, setDrawing] = useState(false);
  const [media, setMedia] = useState<HTMLMediaElement | null>(null);
  const [playing, setPlaying] = useState(false);
  const [muted, setMuted] = useState(false);
  const [time, setTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [seek, setSeek] = useState("");
  const [segment, setSegment] = useState({ start: "", end: "" });
  const ids = { region: useId(), segment: useId(), seek: useId(), help: useId(), error: useId() };
  const seconds = useMemo(
    () =>
      new Intl.NumberFormat(language, {
        style: "unit",
        unit: "second",
        maximumFractionDigits: 0,
      }),
    [language],
  );

  useEffect(() => {
    let live = true;
    loadCanvasPanel().then(
      () => live && setLoaded(true),
      () => live && setFailed(true),
    );
    return () => {
      live = false;
    };
  }, []);

  // Point the panel at its Canvas: the Manifest's first, or one made from the image service.
  useEffect(() => {
    const element = panel.current;
    const vault = globalVault();
    if (!loaded || element === null || vault === undefined) {
      return undefined;
    }
    let live = true;
    if (imageService === null && manifestId !== null) {
      element.setAttribute("manifest-id", manifestId);
    }
    resolveCanvas(element, vault).then(
      (canvas) => {
        if (!live) {
          return;
        }
        if (canvas === null) {
          setFailed(true);
          return;
        }
        element.setAttribute("manifest-id", canvas.manifestId);
        element.setAttribute("canvas-id", canvas.canvasId);
        setShown(canvas);
      },
      () => live && setFailed(true),
    );
    return () => {
      live = false;
    };
  }, [loaded, manifestId, imageService]);

  // A Sound or Video Canvas: Canvas Panel attaches its media element late (spike S5, gap 6).
  useEffect(() => {
    if (shown === null || media !== null) {
      return undefined;
    }
    const timer = setInterval(() => {
      const element = panel.current?.mediaElement?.current ?? null;
      if (element !== null) {
        setMedia(element);
      }
    }, 300);
    return () => clearInterval(timer);
  }, [shown, media]);

  useEffect(() => {
    if (media === null) {
      return undefined;
    }
    const update = () => {
      setPlaying(!media.paused);
      setMuted(media.muted);
      setTime(media.currentTime);
      setDuration(Number.isFinite(media.duration) ? media.duration : 0);
    };
    const events = [
      "play",
      "pause",
      "timeupdate",
      "volumechange",
      "durationchange",
      "loadedmetadata",
    ];
    for (const event of events) {
      media.addEventListener(event, update);
    }
    update();
    return () => {
      for (const event of events) {
        media.removeEventListener(event, update);
      }
    };
  }, [media]);

  const clamped = useCallback(
    (fields: BoxFields): Box | null => {
      const numbers = numbersOf(fields);
      if (numbers === null || shown === null) {
        return null;
      }
      return clampRegion({ unit: "px", ...numbers }, shown.width, shown.height);
    },
    [shown],
  );

  const showRegion = () => {
    const region = clamped(box);
    setBoxError(region === null);
    if (region !== null && shown !== null) {
      setBox(fieldsOf(region));
      panel.current?.setContentStateFromText?.(
        regionContentState(shown.manifestId, shown.canvasId, region),
        true,
      );
    }
  };

  const takeCurrentView = () => {
    const state = panel.current?.getContentState?.();
    const view = state === undefined ? null : xywhOf(state.contentState.id);
    const region = view === null ? null : clamped(fieldsOf(view));
    setBoxError(region === null);
    if (region !== null) {
      setBox(fieldsOf(region));
    }
  };

  const toggleDrawing = () => {
    const element = panel.current;
    if (element === null) {
      return;
    }
    if (drawing) {
      element.disableContentStateSelection?.();
      setDrawing(false);
      return;
    }
    element.enableContentStateSelection?.((event: ContentStateSelectionEvent) => {
      const { spatial } = event.selection;
      const region = clamped(fieldsOf(spatial));
      setBoxError(region === null);
      if (region !== null) {
        setBox(fieldsOf(region));
      }
    });
    setDrawing(true);
  };

  const addRegion = () => {
    const region = clamped(box);
    setBoxError(region === null);
    if (region === null || shown === null || onAddFragment === null) {
      return;
    }
    onAddFragment(
      imageService === null
        ? {
            target: `${shown.canvasId}#xywh=${[region.x, region.y, region.width, region.height].join(",")}`,
            conformsTo: null,
            format: null,
          }
        : {
            target: imageRegionUrl(imageService, region),
            conformsTo: IMAGE_API_ID,
            format: "image/jpeg",
          },
    );
  };

  const addSegment = () => {
    const start = Number(segment.start);
    const end = Number(segment.end);
    if (shown === null || onAddFragment === null || !(start >= 0 && end > start)) {
      setBoxError(true);
      return;
    }
    onAddFragment({
      target: `${shown.canvasId}#t=${String(start)},${String(end)}`,
      conformsTo: null,
      format: null,
    });
  };

  const isMedia = media !== null;
  return (
    <div className="flex flex-col gap-3" data-testid="iiif-viewer">
      {failed && <p className={ERROR}>{t("iiif.failed")}</p>}
      {!loaded && !failed && <p className={HELP}>{t("iiif.loading")}</p>}
      {loaded && (
        <div className="overflow-hidden rounded-control border border-line-strong">
          <canvas-panel
            ref={panel}
            height={VIEWER_HEIGHT}
            tabIndex={0}
            role={VIEWER_ROLE}
            aria-label={t("iiif.viewer_label", { name })}
            aria-describedby={ids.help}
            data-image-service={imageService ?? undefined}
          />
        </div>
      )}
      <p id={ids.help} className={HELP}>
        {t("iiif.keyboard_help")}
      </p>
      {shown !== null && !isMedia && onAddFragment !== null && (
        <fieldset
          className="flex flex-col gap-2"
          aria-describedby={boxError ? ids.error : undefined}
        >
          <legend className={LABEL}>{t("iiif.region", { name })}</legend>
          <div className={ROW}>
            {BOX_KEYS.map((key) => (
              <div key={key} className={FIELD}>
                <label htmlFor={`${ids.region}-${key}`} className={LABEL}>
                  {t(`iiif.box.${key}`)}
                </label>
                <input
                  id={`${ids.region}-${key}`}
                  type="number"
                  min={0}
                  step={1}
                  inputMode="numeric"
                  className={`${INPUT} w-28`}
                  value={box[key]}
                  onChange={(event) =>
                    setBox((current) => ({ ...current, [key]: event.target.value }))
                  }
                />
              </div>
            ))}
          </div>
          <div className="flex flex-wrap gap-2">
            <button type="button" className={SMALL_BUTTON} onClick={takeCurrentView}>
              {t("iiif.use_view")}
            </button>
            <button
              type="button"
              className={SMALL_BUTTON}
              aria-pressed={drawing}
              onClick={toggleDrawing}
            >
              {t("iiif.draw")}
            </button>
            <button type="button" className={SMALL_BUTTON} onClick={showRegion}>
              {t("iiif.show_region")}
            </button>
            <button type="button" className={SECONDARY_BUTTON} onClick={addRegion}>
              {t("iiif.add_region")}
            </button>
          </div>
          <p className={HELP}>
            {t("iiif.canvas_size", { width: shown.width, height: shown.height })}
          </p>
        </fieldset>
      )}
      {isMedia && (
        <div className="flex flex-col gap-2" role="group" aria-label={t("iiif.player", { name })}>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              className={SMALL_BUTTON}
              onClick={() =>
                playing ? panel.current?.mediaActions?.pause() : panel.current?.mediaActions?.play()
              }
            >
              {t(playing ? "iiif.pause" : "iiif.play")}
            </button>
            <button
              type="button"
              className={SMALL_BUTTON}
              aria-pressed={muted}
              onClick={() =>
                muted ? panel.current?.mediaActions?.unmute() : panel.current?.mediaActions?.mute()
              }
            >
              {t("iiif.mute")}
            </button>
            <p className="text-ink" data-testid="media-time">
              {t("iiif.time", { current: seconds.format(time), total: seconds.format(duration) })}
            </p>
          </div>
          <form
            className={ROW}
            onSubmit={(event) => {
              event.preventDefault();
              const target = Number(seek);
              if (Number.isFinite(target) && target >= 0) {
                panel.current?.mediaActions?.setTime(target);
              }
            }}
          >
            <div className={FIELD}>
              <label htmlFor={ids.seek} className={LABEL}>
                {t("iiif.seek")}
              </label>
              <input
                id={ids.seek}
                type="number"
                min={0}
                className={`${INPUT} w-28`}
                value={seek}
                onChange={(event) => setSeek(event.target.value)}
              />
            </div>
            <button type="submit" className={SMALL_BUTTON}>
              {t("iiif.go")}
            </button>
          </form>
          {onAddFragment !== null && (
            <fieldset className="flex flex-col gap-2">
              <legend className={LABEL}>{t("iiif.segment", { name })}</legend>
              <div className={ROW}>
                {SEGMENT_KEYS.map((key) => (
                  <div key={key} className={FIELD}>
                    <label htmlFor={`${ids.segment}-${key}`} className={LABEL}>
                      {t(`iiif.segment_${key}`)}
                    </label>
                    <input
                      id={`${ids.segment}-${key}`}
                      type="number"
                      min={0}
                      className={`${INPUT} w-28`}
                      value={segment[key]}
                      onChange={(event) =>
                        setSegment((current) => ({ ...current, [key]: event.target.value }))
                      }
                    />
                  </div>
                ))}
                <button type="button" className={SECONDARY_BUTTON} onClick={addSegment}>
                  {t("iiif.add_segment")}
                </button>
              </div>
            </fieldset>
          )}
        </div>
      )}
      {boxError && (
        <p id={ids.error} className={ERROR}>
          {t("iiif.bad_region")}
        </p>
      )}
    </div>
  );
}
