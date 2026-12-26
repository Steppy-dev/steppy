/**
 * The suggestions at the end of an interactive guide: what the manifest may
 * say, how addresses are resolved, the block in the three templates, and the
 * cancellable ``steppy:next`` event.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { SteppyGuide, type AnimatorLike } from '../src/steppy-guide.js';
import { parseManifest } from '../src/manifest/parse.js';
import type { GuideManifest, NextGuide, TemplateMode } from '../src/manifest/schema.js';
import { resolveNext } from '../src/manifest/urls.js';
import { makeManifest } from './fixtures.js';

const GUIDE = 'https://guides.example.test/v2/create-invoice/guide.json';

const SEND: NextGuide = {
  slug: 'send-invoice',
  title: { fr: 'Envoyer une facture', nl: 'Een factuur versturen' },
  description: { fr: 'En deux étapes.' },
  href: {
    fr: '../send-invoice/interactive.html?lang=fr',
    nl: '../send-invoice/interactive.html?lang=nl',
  },
};
const PRODUCT: NextGuide = {
  slug: 'add-product',
  title: { fr: 'Ajouter un produit' },
  description: null,
  href: { fr: '../add-product/fr.html', nl: '../add-product/nl.html' },
};
const DOCS: NextGuide = {
  slug: null,
  title: { fr: 'La documentation' },
  description: null,
  href: { fr: 'https://docs.example.com/' },
};

describe('the manifest', () => {
  it('accepts a list of suggestions and keeps it', () => {
    const result = parseManifest({ ...makeManifest(), next: [SEND, PRODUCT, DOCS] });
    expect(result.ok && result.manifest.next).toEqual([SEND, PRODUCT, DOCS]);
  });

  it('has no next key when the guide suggests nothing', () => {
    const result = parseManifest(makeManifest());
    expect(result.ok && 'next' in result.manifest).toBe(false);
  });

  it('refuses a suggestion without a title', () => {
    const result = parseManifest({ ...makeManifest(), next: [{ ...SEND, title: undefined }] });
    expect(result.ok).toBe(false);
  });
});

describe('resolveNext', () => {
  const resolved = (next: NextGuide[], base: string | null = GUIDE) =>
    resolveNext(makeManifest({ next }), base).next;

  it('resolves addresses against the manifest, keeping a version prefix', () => {
    expect(resolved([SEND, DOCS])).toEqual([
      {
        ...SEND,
        href: {
          fr: 'https://guides.example.test/v2/send-invoice/interactive.html?lang=fr',
          nl: 'https://guides.example.test/v2/send-invoice/interactive.html?lang=nl',
        },
      },
      DOCS,
    ]);
  });

  it.each(['javascript:alert(1)', 'JaVaScRiPt:alert(1)', 'data:text/html,x', 'file:///etc/passwd', 'mailto:a@b.c'])(
    'drops a suggestion that leads to %s',
    (address) => {
      expect(resolved([{ ...SEND, href: { fr: address } }, PRODUCT])).toHaveLength(1);
      expect(resolved([{ ...SEND, href: { fr: address } }], null)).toEqual([]);
    },
  );

  it('keeps the languages whose address is fine', () => {
    const [guide] = resolved([{ ...SEND, href: { fr: 'javascript:alert(1)', nl: './nl.html' } }])!;
    expect(guide!.href).toEqual({ nl: 'https://guides.example.test/v2/create-invoice/nl.html' });
  });

  it('keeps a guide only the host can open, and drops an entry that leads nowhere', () => {
    expect(resolved([{ ...SEND, href: null }, { ...DOCS, href: null }])).toEqual([{ ...SEND, href: null }]);
  });

  it('leaves addresses as written when the manifest has no address of its own', () => {
    expect(resolved([SEND], null)).toEqual([SEND]);
  });

  it('returns the same manifest when there is nothing to resolve', () => {
    const manifest = makeManifest();
    expect(resolveNext(manifest, GUIDE)).toBe(manifest);
  });
});

// ── In the player ────────────────────────────────────────────────────────

function stubAnimator(): AnimatorLike {
  return {
    setTimings: () => {},
    setStage: () => {},
    refreshDom: () => {},
    hide: () => {},
    abort: () => {},
    travelToTarget: async () => {},
    playTargetAction: async () => {},
  };
}

const settle = async (el: SteppyGuide): Promise<void> => {
  for (let i = 0; i < 6; i++) {
    await vi.advanceTimersByTimeAsync(20);
    await el.updateComplete;
  }
};

/** Two steps, so that "the last one" is not also the first. */
function twoSteps(overrides: Partial<GuideManifest> = {}): GuideManifest {
  const step = makeManifest().steps[0]!;
  return makeManifest({
    steps: [step, { ...step, id: 'step-2', index: 2 }],
    ...overrides,
  });
}

async function mount(manifest: GuideManifest, template: TemplateMode = 'overlay'): Promise<SteppyGuide> {
  vi.spyOn(globalThis, 'fetch').mockImplementationOnce(async () => {
    const response = new Response(JSON.stringify(manifest), { status: 200 });
    Object.defineProperty(response, 'url', { value: GUIDE });
    return response;
  });
  const el = document.createElement('steppy-guide') as SteppyGuide;
  el.template = template;
  el.src = GUIDE;
  document.body.appendChild(el);
  await settle(el);
  return el;
}

async function finish(el: SteppyGuide, steps = 2): Promise<void> {
  for (let i = 0; i < steps; i++) {
    el.next();
    await settle(el);
  }
}

const $ = (el: SteppyGuide, selector: string) => el.shadowRoot!.querySelector<HTMLElement>(selector);
const text = (node: Element | null) => (node?.textContent ?? '').replace(/\s+/g, ' ').trim();

describe('the end of a guide', () => {
  let original: typeof SteppyGuide.createAnimator;
  beforeEach(() => {
    vi.useFakeTimers();
    original = SteppyGuide.createAnimator;
    SteppyGuide.createAnimator = stubAnimator;
  });
  afterEach(() => {
    SteppyGuide.createAnimator = original;
    document.body.innerHTML = '';
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  describe.each<[TemplateMode, string]>([
    ['overlay', '.steppy-overlay-end > .steppy-next-guides'],
    ['sidebar', '.steppy-timeline > li:last-child > .steppy-next-guides'],
    ['inline', '.steppy-inline-bar > .steppy-next-guides'],
  ])('%s', (template, place) => {
    it('shows the block in its place, only once completed', async () => {
      const el = await mount(twoSteps({ next: [SEND, PRODUCT, DOCS] }), template);
      expect($(el, '.steppy-next-guides')).toBeNull();
      await finish(el);
      const block = $(el, place)!;
      expect(block).not.toBeNull();
      expect(block.getAttribute('aria-label')).toBe('À suivre');
      expect(text(block.querySelector('.steppy-next-guides-heading'))).toBe('À suivre');
      expect(text(block.querySelector('.steppy-restart'))).toBe('Recommencer');
      const main = block.querySelector('a.steppy-next-guides-main')!;
      expect(text(main)).toBe('Envoyer une facture En deux étapes. →');
      expect(main.getAttribute('href')).toBe(
        'https://guides.example.test/v2/send-invoice/interactive.html?lang=fr',
      );
      expect([...block.querySelectorAll('.steppy-next-guides-more a')].map((a) => a.getAttribute('href'))).toEqual([
        'https://guides.example.test/v2/add-product/fr.html',
        'https://docs.example.com/',
      ]);
      expect($(el, '.steppy-state')).toBeNull();
    });

    it('takes the block away when the reader goes back or starts over', async () => {
      const el = await mount(twoSteps({ next: [SEND] }), template);
      await finish(el);
      el.prev();
      await settle(el);
      expect($(el, '.steppy-next-guides')).toBeNull();
      await finish(el);
      expect($(el, '.steppy-next-guides')).not.toBeNull();
      $(el, '.steppy-next-guides .steppy-restart')!.click();
      await settle(el);
      expect($(el, '.steppy-next-guides')).toBeNull();
      expect(text($(el, '.steppy-progress, .steppy-counter'))).toMatch(/^(Étape 1 sur 2|1\/2)$/);
    });

    it('still says the guide is done when it suggests nothing', async () => {
      const el = await mount(twoSteps(), template);
      await finish(el);
      expect($(el, '.steppy-next-guides')).toBeNull();
      expect(text($(el, '.steppy-state'))).toBe('Terminé !');
    });
  });

  it('follows the reader’s language, with the default one where a text is missing', async () => {
    const el = await mount(twoSteps({ next: [SEND, PRODUCT, DOCS] }));
    el.locale = 'nl';
    await settle(el);
    await finish(el);
    expect(text($(el, '.steppy-next-guides-heading'))).toBe('Hierna');
    expect(text($(el, '.steppy-next-guides-main'))).toBe('Een factuur versturen En deux étapes. →');
    expect($(el, '.steppy-next-guides-main')!.getAttribute('href')).toContain('?lang=nl');
    const more = [...el.shadowRoot!.querySelectorAll('.steppy-next-guides-more a')];
    expect(more.map(text)).toEqual(['Ajouter un produit', 'La documentation']);
    expect(more[0]!.getAttribute('href')).toBe('https://guides.example.test/v2/add-product/nl.html');
  });

  it('stays completed when the language, layout or cursor changes', async () => {
    const el = await mount(twoSteps({ next: [SEND] }));
    const complete = vi.fn();
    el.addEventListener('steppy:complete', complete);
    await finish(el);
    expect(complete).toHaveBeenCalledTimes(1);
    for (const change of [
      () => (el.locale = 'nl'),
      () => (el.variant = 'mobile'),
      () => (el.cursor = 'off'),
      () => (el.template = 'sidebar'),
    ]) {
      change();
      await settle(el);
      await vi.advanceTimersByTimeAsync(2000);
      await settle(el);
      expect($(el, '.steppy-next-guides')).not.toBeNull();
      expect($(el, '.steppy-hotspot')).toBeNull();
    }
    expect(complete).toHaveBeenCalledTimes(1);
    expect($(el, 'img')!.getAttribute('src')).toContain('/nl/mobile/');
  });

  it('drops a cursor still on its way when "Next" ends the guide', async () => {
    let arrive = (): void => {};
    SteppyGuide.createAnimator = () => ({
      ...stubAnimator(),
      travelToTarget: () => new Promise<void>((resolve) => (arrive = resolve)),
    });
    const el = await mount(twoSteps({ next: [SEND] }));
    const complete = vi.fn();
    el.addEventListener('steppy:complete', complete);
    await finish(el);
    expect($(el, '.steppy-next-guides')).not.toBeNull();
    arrive();
    await settle(el);
    expect((el as unknown as { waitingForInput: boolean }).waitingForInput).toBe(false);
    el.shadowRoot!.querySelector<HTMLElement>('.steppy-stage')!.click();
    await settle(el);
    expect($(el, '.steppy-miss-toast')).toBeNull();
    expect(complete).toHaveBeenCalledTimes(1);
  });

  describe('steppy:next', () => {
    /** Click ``target``; returns the event and whether the browser would follow the link. */
    function click(el: SteppyGuide, target: HTMLElement, init: MouseEventInit = {}, cancel = false) {
      const events: CustomEvent[] = [];
      document.body.addEventListener(
        'steppy:next',
        (e) => {
          events.push(e as CustomEvent);
          if (cancel) e.preventDefault();
        },
        { once: true },
      );
      const ev = new MouseEvent('click', { bubbles: true, composed: true, cancelable: true, ...init });
      let followed = true;
      const stop = (e: Event): void => {
        followed = !e.defaultPrevented;
        e.preventDefault();
      };
      document.addEventListener('click', stop, { once: true });
      target.dispatchEvent(ev);
      return { events, followed };
    }

    it('says where the reader is going, then lets the link through', async () => {
      const el = await mount(twoSteps({ next: [SEND, DOCS] }));
      await finish(el);
      const { events, followed } = click(el, $(el, '.steppy-next-guides-main')!);
      expect(events.map((e) => e.detail)).toEqual([
        {
          slug: 'invoices',
          nextSlug: 'send-invoice',
          locale: 'fr',
          href: 'https://guides.example.test/v2/send-invoice/interactive.html?lang=fr',
        },
      ]);
      expect(followed).toBe(true);
    });

    it('leaves the navigation to a host that cancels it', async () => {
      const el = await mount(twoSteps({ next: [SEND] }));
      await finish(el);
      expect(click(el, $(el, '.steppy-next-guides-main')!, {}, true).followed).toBe(false);
    });

    it('names no guide for an outside address', async () => {
      const el = await mount(twoSteps({ next: [SEND, DOCS] }));
      await finish(el);
      const { events } = click(el, $(el, '.steppy-next-guides-more a')!);
      expect(events[0]!.detail).toMatchObject({ nextSlug: null, href: 'https://docs.example.com/' });
    });

    it('does not claim a click meant for a new tab', async () => {
      const el = await mount(twoSteps({ next: [SEND] }));
      await finish(el);
      const { events, followed } = click(el, $(el, '.steppy-next-guides-main')!, { ctrlKey: true }, true);
      expect(events).toEqual([]);
      expect(followed).toBe(true);
    });

    it('offers a button for a guide only the host can open', async () => {
      const el = await mount(twoSteps({ next: [{ ...SEND, href: null }] }));
      await finish(el);
      const main = $(el, 'button.steppy-next-guides-main')!;
      expect(main.getAttribute('role')).toBe('link');
      expect(click(el, main).events[0]!.detail).toMatchObject({ nextSlug: 'send-invoice', href: null });
    });
  });
});
