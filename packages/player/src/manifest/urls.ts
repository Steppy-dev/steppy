/**
 * Where a manifest's screenshots are, and where its suggestions lead.
 *
 * A frame's `screenshot` is written relative to the manifest (a static build:
 * `../assets/<slug>/step-01.png` beside `<slug>/guide.json`), root-relative
 * (the Angular target: `/assets/<role>/<slug>/step-01.png`) or absolute. An
 * `<img src>` resolves against the page it sits in, not against the file the
 * address came from, so a player mounted on a guide from another origin asked
 * the page's own origin for every screenshot. Inside a static build's
 * `interactive.html` that never showed: the page sits beside `guide.json`.
 *
 * The player resolves every address once, when the manifest loads, so each
 * reader of a frame sees the same absolute URL. The video renderer does not
 * come through here: its manifest is inlined into a harness written beside the
 * screenshots, and has no URL of its own.
 */

import type { Capture, GuideManifest, NextGuide } from './schema.js';

/**
 * The URL a manifest's relative addresses are relative to.
 *
 * `responseUrl` first: it is where the manifest was finally read from, after
 * any redirect, which is what a stylesheet's `url()` resolves against too.
 * Then `src` against the document. `null` when neither yields a URL (a
 * relative `src` in a document whose base is `about:blank`), in which case the
 * addresses are left as written.
 */
export function manifestBaseUrl(
  responseUrl: string | null | undefined,
  src: string,
  documentBase: string,
): URL | null {
  if (responseUrl) {
    try {
      return new URL(responseUrl);
    } catch {
      // Fall through to src.
    }
  }
  try {
    return new URL(src, documentBase);
  } catch {
    return null;
  }
}

/**
 * The manifest with every frame's `screenshot` resolved against `base`.
 *
 * Absolute and root-relative addresses keep their meaning (`new URL` leaves an
 * absolute one as it is, and a root-relative one lands on `base`'s origin,
 * which is the manifest's). An address that does not parse is kept as
 * written. Returns a new manifest; the one passed in is not changed.
 */
export function resolveScreenshots(manifest: GuideManifest, base: URL | string): GuideManifest {
  const resolve = (address: string): string => {
    try {
      return new URL(address, base).href;
    } catch {
      return address;
    }
  };
  return {
    ...manifest,
    steps: manifest.steps.map((step) => ({
      ...step,
      captures: Object.fromEntries(
        Object.entries(step.captures).map(([locale, byLayout]) => [
          locale,
          Object.fromEntries(
            Object.entries(byLayout).map(([layout, capture]): [string, Capture] => [
              layout,
              {
                ...capture,
                frames: capture.frames.map((frame) => ({
                  ...frame,
                  screenshot: resolve(frame.screenshot),
                })),
              },
            ]),
          ),
        ]),
      ),
    })),
  };
}

/** Stands in for a base that is unknown, to read an address's own scheme. */
const NO_BASE = 'http://relative.invalid/';

/**
 * The manifest with every `next` address resolved against `base`, the way
 * screenshots are, and anything that is not http(s) removed.
 *
 * These addresses become links, so `javascript:` and the like must never get
 * through, whoever wrote the manifest. A suggestion left with neither an
 * address nor a slug leads nowhere and is dropped. With no `base` the relative
 * addresses are kept as written, like the screenshots.
 */
export function resolveNext(manifest: GuideManifest, base: URL | string | null): GuideManifest {
  if (!manifest.next) return manifest;
  const resolve = (address: string): string | null => {
    try {
      const url = new URL(address, base ?? NO_BASE);
      if (url.protocol !== 'http:' && url.protocol !== 'https:') return null;
      return base ? url.href : address;
    } catch {
      return null;
    }
  };
  const next: NextGuide[] = [];
  for (const guide of manifest.next) {
    const href: Record<string, string> = {};
    for (const [locale, address] of Object.entries(guide.href ?? {})) {
      const resolved = resolve(address);
      if (resolved !== null) href[locale] = resolved;
    }
    const hasHref = Object.keys(href).length > 0;
    // An address that was refused must not fall back to "the host navigates".
    if (!hasHref && (guide.href !== null || guide.slug === null)) continue;
    next.push({ ...guide, href: hasHref ? href : null });
  }
  return { ...manifest, next };
}
