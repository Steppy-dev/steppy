/**
 * Shared chrome fragments composed by the three templates. Pure functions over
 * {@link TemplateContext} — no state, no engine logic. Each template arranges
 * these into its own layout.
 */

import { css, html, nothing, type TemplateResult } from 'lit';

import { format, type UiStrings } from '../i18n/ui-strings.js';
import type { NextGuideView, TemplateContext, TemplateId } from './types.js';

const TEMPLATE_LABEL_KEY: Record<TemplateId, keyof UiStrings> = {
  sidebar: 'templateSidebar',
  overlay: 'templateOverlay',
  inline: 'templateInline',
};

export function renderProgress(ctx: TemplateContext): TemplateResult {
  return html`<span class="steppy-progress" aria-live="polite"
    >${format(ctx.ui.progress, { current: ctx.currentIndex, total: ctx.total })}</span
  >`;
}

/** Compact "i/n" counter (inline + sidebar footers). */
export function renderCounter(ctx: TemplateContext): TemplateResult {
  return html`<span class="steppy-counter" aria-live="polite"
    >${ctx.currentIndex}/${ctx.total}</span
  >`;
}

export function renderPrev(ctx: TemplateContext): TemplateResult {
  return html`<button
    class="steppy-btn steppy-prev"
    @click=${ctx.onPrev}
    ?disabled=${ctx.prevDisabled}
  >
    ${ctx.ui.previous}
  </button>`;
}

export function renderNext(ctx: TemplateContext): TemplateResult {
  return html`<button
    class="steppy-btn steppy-next"
    @click=${ctx.onNext}
    ?disabled=${ctx.nextDisabled}
  >
    ${ctx.ui.next}
  </button>`;
}

export function renderRestart(ctx: TemplateContext): TemplateResult {
  return html`<button class="steppy-btn steppy-restart" @click=${ctx.onRestart}>
    ${ctx.ui.restart}
  </button>`;
}

/** A suggestion as a real link, so it can be opened in a new tab or copied. Only
 *  a guide whose address the build could not know is a button. */
function renderNextLink(
  ctx: TemplateContext,
  guide: NextGuideView,
  cls: string,
  content: TemplateResult | string,
): TemplateResult {
  const onClick = (ev: MouseEvent): void => ctx.onNextGuide(guide, ev);
  return guide.href === null
    ? html`<button type="button" role="link" class=${cls} @click=${onClick}>${content}</button>`
    : html`<a class=${cls} href=${guide.href} @click=${onClick}>${content}</a>`;
}

/**
 * The suggestions of a completed guide, with a way to start over; ``nothing``
 * before the end, or when there are none ({@link renderDone} then says so).
 * Same block in every template; each one only places it.
 */
export function renderNextGuides(ctx: TemplateContext): TemplateResult | typeof nothing {
  const [main, ...more] = ctx.nextGuides;
  if (!ctx.completed || !main) return nothing;
  return html`<nav class="steppy-next-guides" aria-label=${ctx.ui.nextUp}>
    <div class="steppy-next-guides-head">
      <h3 class="steppy-next-guides-heading">${ctx.ui.nextUp}</h3>
      ${renderRestart(ctx)}
    </div>
    ${renderNextLink(
      ctx,
      main,
      'steppy-next-guides-main',
      html`<span class="steppy-next-guides-text">
          <span class="steppy-next-guides-title">${main.title}</span>
          ${main.description
            ? html`<span class="steppy-next-guides-description">${main.description}</span>`
            : nothing}
        </span>
        <span class="steppy-next-guides-arrow" aria-hidden="true">→</span>`,
    )}
    ${more.length > 0
      ? html`<ul class="steppy-next-guides-more">
          ${more.map(
            (guide) => html`<li>
              ${renderNextLink(ctx, guide, 'steppy-next-guides-link', guide.title)}
              ${guide.description
                ? html`<span class="steppy-next-guides-description">${guide.description}</span>`
                : nothing}
            </li>`,
          )}
        </ul>`
      : nothing}
  </nav>`;
}

/** The "done" line of a completed guide that suggests nothing. */
export function renderDone(ctx: TemplateContext): TemplateResult | typeof nothing {
  if (!ctx.completed || ctx.nextGuides.length > 0) return nothing;
  return html`<div class="steppy-state">${ctx.ui.done}</div>`;
}

/** Shared by the three templates, so it is not part of any one's styles. */
export const nextGuidesStyles = css`
  .steppy-next-guides {
    box-sizing: border-box;
    width: 100%;
    color: var(--steppy-fg);
    line-height: 1.45;
  }
  .steppy-next-guides-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    margin-bottom: 10px;
    font-size: 14px;
  }
  .steppy-next-guides-heading {
    margin: 0;
    font-family: var(--steppy-font-serif);
    font-size: 18px;
    font-weight: 600;
  }
  .steppy-next-guides-main {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    box-sizing: border-box;
    width: 100%;
    padding: 12px 14px;
    font: inherit;
    text-align: left;
    text-decoration: none;
    color: var(--steppy-fg);
    background: var(--steppy-surface);
    border: 1px solid var(--steppy-border);
    border-left: 4px solid var(--steppy-accent);
    border-radius: 8px;
    cursor: pointer;
  }
  .steppy-next-guides-main:hover {
    border-color: var(--steppy-accent);
  }
  .steppy-next-guides-main:focus-visible,
  .steppy-next-guides-link:focus-visible {
    outline: 3px solid var(--steppy-accent);
    outline-offset: 2px;
  }
  .steppy-next-guides-text {
    min-width: 0;
    overflow-wrap: anywhere;
  }
  .steppy-next-guides-title {
    display: block;
    font-size: 16px;
    font-weight: 700;
  }
  .steppy-next-guides-description {
    display: block;
    margin-top: 2px;
    font-size: 13px;
    color: var(--steppy-muted);
  }
  .steppy-next-guides-arrow {
    flex: 0 0 auto;
    font-size: 20px;
    line-height: 1;
    color: var(--steppy-accent);
  }
  .steppy-next-guides-more {
    list-style: none;
    margin: 12px 0 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 8px;
    font-size: 14px;
    overflow-wrap: anywhere;
  }
  .steppy-next-guides-link {
    padding: 0;
    font: inherit;
    text-align: left;
    text-decoration: underline;
    color: var(--steppy-fg);
    background: none;
    border: 0;
    cursor: pointer;
  }
`;

/**
 * A locale's name in its own language ("Français", "Nederlands"), the way the
 * static pages' picker labels it. Falls back to the code itself when the
 * runtime cannot name it (an invalid tag, or a tag it does not know).
 */
export function localeLabel(locale: string): string {
  let name: string | undefined;
  try {
    name = new Intl.DisplayNames([locale], { type: 'language' }).of(locale);
  } catch {
    return locale;
  }
  if (!name || name === locale) return locale;
  return name.charAt(0).toLocaleUpperCase(locale) + name.slice(1);
}

export function renderLocaleSelect(ctx: TemplateContext): TemplateResult | typeof nothing {
  if (ctx.locales.length <= 1) return nothing;
  return html`<label class="steppy-field">
    ${ctx.ui.localeSwitcher}
    <select @change=${ctx.onLocaleChange} .value=${ctx.activeLocale}>
      ${ctx.locales.map(
        (loc) =>
          html`<option value=${loc} lang=${loc} ?selected=${loc === ctx.activeLocale}>
            ${localeLabel(loc)}
          </option>`,
      )}
    </select>
  </label>`;
}

export function renderLayoutSelect(ctx: TemplateContext): TemplateResult | typeof nothing {
  if (ctx.layouts.length <= 1 || ctx.hideLayoutSwitcher) return nothing;
  return html`<label class="steppy-field">
    ${ctx.ui.variantSwitcher}
    <select @change=${ctx.onLayoutChange} .value=${ctx.activeLayout ?? ''}>
      ${ctx.layouts.map(
        (lay) =>
          html`<option value=${lay} ?selected=${lay === ctx.activeLayout}>${lay}</option>`,
      )}
    </select>
  </label>`;
}

/** Segmented [Sidebar | Overlay | Inline] control (active = dark fill). */
export function renderTemplateSwitcher(ctx: TemplateContext): TemplateResult {
  return html`<div class="steppy-seg" role="group" aria-label=${ctx.ui.templateSwitcher}>
    ${ctx.templates.map((t) => {
      const active = t === ctx.activeTemplate;
      return html`<button
        type="button"
        class="steppy-seg-btn"
        aria-current=${active ? 'true' : 'false'}
        @click=${() => ctx.onTemplateChange(t)}
      >
        ${ctx.ui[TEMPLATE_LABEL_KEY[t]]}
      </button>`;
    })}
  </div>`;
}
