/**
 * Screenshots are resolved against the manifest's URL, not the host page.
 *
 * A static build writes `../assets/<slug>/step-NN.png` beside
 * `<slug>/guide.json`, the Angular target `/assets/<role>/<slug>/step-NN.png`.
 * A player mounted on a hosted guide from another origin used to ask the
 * host's own origin for every screenshot.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import '../src/index.js';
import { SteppyGuide, type AnimatorLike } from '../src/steppy-guide.js';
import type { GuideManifest } from '../src/manifest/schema.js';
import { manifestBaseUrl, resolveScreenshots } from '../src/manifest/urls.js';
import { makeManifest } from './fixtures.js';

const GUIDE = 'https://guides.example.test/editor/invoices/guide.json';

/** `makeManifest()` with every frame's screenshot replaced by `address(locale, layout)`. */
function withScreenshots(address: (locale: string, layout: string) => string): GuideManifest {
  const manifest = makeManifest();
  for (const step of manifest.steps) {
    for (const [locale, byLayout] of Object.entries(step.captures)) {
      for (const [layout, capture] of Object.entries(byLayout)) {
        for (const frame of capture.frames) frame.screenshot = address(locale, layout);
      }
    }
  }
  return manifest;
}

function screenshots(manifest: GuideManifest): string[] {
  return manifest.steps.flatMap((step) =>
    Object.values(step.captures).flatMap((byLayout) =>
      Object.values(byLayout).flatMap((capture) => capture.frames.map((f) => f.screenshot)),
    ),
  );
}

describe('resolveScreenshots', () => {
  it('resolves a static build’s relative address against the manifest', () => {
    const manifest = withScreenshots((locale, layout) => `../assets/invoices/${locale}/${layout}/step-01.png`);
    const resolved = resolveScreenshots(manifest, GUIDE);
    expect(resolved.steps[0]!.captures.fr!.desktop!.frames[0]!.screenshot).toBe(
      'https://guides.example.test/editor/assets/invoices/fr/desktop/step-01.png',
    );
    expect(screenshots(resolved)).toEqual([
      'https://guides.example.test/editor/assets/invoices/fr/desktop/step-01.png',
      'https://guides.example.test/editor/assets/invoices/fr/mobile/step-01.png',
      'https://guides.example.test/editor/assets/invoices/nl/desktop/step-01.png',
      'https://guides.example.test/editor/assets/invoices/nl/mobile/step-01.png',
    ]);
  });

  it('puts a root-relative address (the Angular target) on the manifest’s origin', () => {
    const manifest = withScreenshots(() => '/assets/editor/invoices/step-01.png');
    expect(screenshots(resolveScreenshots(manifest, GUIDE))).toEqual(
      Array(4).fill('https://guides.example.test/assets/editor/invoices/step-01.png'),
    );
  });

  it('keeps absolute and data addresses as they are', () => {
    const absolute = 'https://cdn.example.test/editor/invoices/step-01.png';
    const data = 'data:image/png;base64,iVBORw0KGgo=';
    const manifest = withScreenshots((_, layout) => (layout === 'desktop' ? absolute : data));
    expect(screenshots(resolveScreenshots(manifest, GUIDE))).toEqual([absolute, data, absolute, data]);
  });

  it('gives a static build’s own page the address it always had', () => {
    // interactive.html sits beside guide.json: resolving against either is one URL.
    const site = 'https://example.test/guides/';
    const manifest = withScreenshots(() => '../assets/invoices/step-01.png');
    const fromManifest = screenshots(resolveScreenshots(manifest, `${site}invoices/guide.json`));
    const fromPage = new URL('../assets/invoices/step-01.png', `${site}invoices/interactive.html`).href;
    expect(fromManifest).toEqual(Array(4).fill(fromPage));
  });

  it('returns a new manifest and leaves the one passed in alone', () => {
    const manifest = withScreenshots(() => '../assets/invoices/step-01.png');
    const before = JSON.stringify(manifest);
    const resolved = resolveScreenshots(manifest, GUIDE);
    expect(JSON.stringify(manifest)).toBe(before);
    expect(resolved).not.toBe(manifest);
    // Everything but the addresses is carried over.
    expect({ ...resolved, steps: [] }).toEqual({ ...manifest, steps: [] });
    expect(resolved.steps[0]!.text).toEqual(manifest.steps[0]!.text);
    expect(resolved.steps[0]!.captures.fr!.desktop!.frames[0]!.cursor).toEqual(
      manifest.steps[0]!.captures.fr!.desktop!.frames[0]!.cursor,
    );
  });
});

describe('manifestBaseUrl', () => {
  it('prefers the URL the response came from (after a redirect)', () => {
    const base = manifestBaseUrl('https://cdn.example.test/v2/invoices/guide.json', GUIDE, 'https://app.example.test/');
    expect(base?.href).toBe('https://cdn.example.test/v2/invoices/guide.json');
  });

  it('falls back to src, against the document', () => {
    expect(manifestBaseUrl('', 'guides/invoices/guide.json', 'https://app.example.test/help/')?.href).toBe(
      'https://app.example.test/help/guides/invoices/guide.json',
    );
    expect(manifestBaseUrl(undefined, GUIDE, 'https://app.example.test/help/')?.href).toBe(GUIDE);
  });

  it('is null when nothing yields a URL', () => {
    expect(manifestBaseUrl('', 'guide.json', 'about:blank')).toBeNull();
  });
});

// ── In the player ────────────────────────────────────────────────────────

function stubAnimator(): AnimatorLike {
  const nextTick = () => new Promise<void>((r) => setTimeout(r, 0));
  return {
    setTimings: () => {},
    setStage: () => {},
    refreshDom: () => {},
    hide: () => {},
    abort: () => {},
    travelToTarget: nextTick,
    playTargetAction: nextTick,
  };
}

/** Mount a player on `src`, its fetch answering `manifest` from `responseUrl`. */
async function mountOn(
  src: string,
  manifest: GuideManifest,
  responseUrl = '',
): Promise<{ el: SteppyGuide; fetched: string[] }> {
  const fetched: string[] = [];
  vi.spyOn(globalThis, 'fetch').mockImplementationOnce(async (input) => {
    fetched.push(String(input));
    const response = new Response(JSON.stringify(manifest), {
      status: 200,
      headers: { 'content-type': 'application/json' },
    });
    if (responseUrl) Object.defineProperty(response, 'url', { value: responseUrl });
    return response;
  });
  const el = document.createElement('steppy-guide') as SteppyGuide;
  const ready = new Promise<void>((resolve) =>
    el.addEventListener('steppy:ready', () => resolve(), { once: true }),
  );
  el.src = src;
  document.body.appendChild(el);
  await ready;
  await el.updateComplete;
  return { el, fetched };
}

function imgSrc(el: SteppyGuide): string | null {
  return el.shadowRoot!.querySelector('.steppy-stage img')!.getAttribute('src');
}

let originalCreateAnimator: typeof SteppyGuide.createAnimator;

beforeEach(() => {
  originalCreateAnimator = SteppyGuide.createAnimator;
  SteppyGuide.createAnimator = () => stubAnimator();
});

afterEach(() => {
  vi.restoreAllMocks();
  SteppyGuide.createAnimator = originalCreateAnimator;
  document.body.innerHTML = '';
  try {
    localStorage.clear();
  } catch {
    /* no-op */
  }
});

describe('<steppy-guide> on a manifest from another origin', () => {
  it('asks the guide’s origin for the screenshots, not the page’s', async () => {
    const manifest = withScreenshots((locale, layout) => `../assets/invoices/${locale}/${layout}/step-01.png`);
    const { el, fetched } = await mountOn(GUIDE, manifest);
    expect(fetched).toEqual([GUIDE]);
    expect(imgSrc(el)).toBe('https://guides.example.test/editor/assets/invoices/fr/desktop/step-01.png');

    // Another layout reads the same resolved manifest.
    el.variant = 'mobile';
    await el.updateComplete;
    expect(imgSrc(el)).toBe('https://guides.example.test/editor/assets/invoices/fr/mobile/step-01.png');
  });

  it('resolves against where the manifest was read from after a redirect', async () => {
    const manifest = withScreenshots(() => '../assets/invoices/step-01.png');
    const { el } = await mountOn(GUIDE, manifest, 'https://cdn.example.test/v2/invoices/guide.json');
    expect(imgSrc(el)).toBe('https://cdn.example.test/v2/assets/invoices/step-01.png');
  });

  it('keeps a root-relative address on the manifest’s origin', async () => {
    const manifest = withScreenshots(() => '/assets/editor/invoices/step-01.png');
    const { el } = await mountOn(GUIDE, manifest);
    expect(imgSrc(el)).toBe('https://guides.example.test/assets/editor/invoices/step-01.png');
  });

  it('keeps an absolute address', async () => {
    const absolute = 'https://cdn.example.test/editor/invoices/step-01.png';
    const { el } = await mountOn(GUIDE, withScreenshots(() => absolute));
    expect(imgSrc(el)).toBe(absolute);
  });

  it('resolves a relative src against the page, as before', async () => {
    const manifest = withScreenshots(() => '../assets/invoices/step-01.png');
    const { el, fetched } = await mountOn('./guide.json', manifest);
    expect(fetched).toEqual(['./guide.json']);
    // The request the browser makes: the same URL with or without this change.
    expect(new URL(imgSrc(el)!, document.baseURI).href).toBe(
      new URL('../assets/invoices/step-01.png', document.baseURI).href,
    );
  });
});
