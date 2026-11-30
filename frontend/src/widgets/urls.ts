/** Web addresses typed into the widgets. */

const HTTP_SCHEME = /^https?:\/\//i;
const WHITESPACE = /\s/;

/**
 * `text` (trimmed) if it is an absolute `http` or `https` URL without spaces, else `null`. The
 * address is kept as typed, not normalized, so that it matches the identifier it was copied from.
 */
export function httpUrl(text: string): string | null {
  const trimmed = text.trim();
  if (!HTTP_SCHEME.test(trimmed) || WHITESPACE.test(trimmed)) {
    return null;
  }
  try {
    const url = new URL(trimmed);
    return url.hostname === "" ? null : trimmed;
  } catch {
    return null;
  }
}
