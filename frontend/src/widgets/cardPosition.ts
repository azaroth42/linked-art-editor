/** Where a card opened from a control goes so that all of it is on screen. */

/** Free space kept between the card and the edges of the window (CSS pixels). */
export const MARGIN = 8;
/** Space between the control and the card. */
const GAP = 4;

export interface Box {
  top: number;
  bottom: number;
  left: number;
}

export interface Size {
  width: number;
  height: number;
}

/**
 * The top left corner, in window coordinates, of a card of `size` for a control at `control`:
 * under it, else above it, else wherever it fits; never outside the window. A card larger than
 * the window starts at its margin (the card scrolls inside).
 */
export function cardPosition(control: Box, size: Size, view: Size): { top: number; left: number } {
  const within = (value: number, length: number, room: number) =>
    Math.max(MARGIN, Math.min(value, room - length - MARGIN));
  const below = control.bottom + GAP;
  const above = control.top - GAP - size.height;
  const fitsBelow = below + size.height + MARGIN <= view.height;
  const top = fitsBelow || above < MARGIN ? below : above;
  return {
    top: within(top, size.height, view.height),
    left: within(control.left, size.width, view.width),
  };
}
