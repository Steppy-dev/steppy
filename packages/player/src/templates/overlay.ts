/**
 * Overlay template — the original/default player presentation: a full-bleed
 * screenshot stage with a floating callout pinned to the highlighted target,
 * and a bottom chrome bar. Lifted from the component verbatim (only the new
 * template switcher is added); engine logic is untouched.
 */

import { css, html, nothing, type TemplateResult } from 'lit';

import {
  renderDone,
  renderLayoutSelect,
  renderLocaleSelect,
  renderNext,
  renderNextGuides,
  renderPrev,
  renderProgress,
  renderRestart,
  renderTemplateSwitcher,
} from './controls.js';
import type { TemplateContext } from './types.js';

export function render(ctx: TemplateContext): TemplateResult {
  const next = renderNextGuides(ctx);
  return html`
    <div class="steppy-wrapper steppy-tpl-overlay">
      <div class="steppy-overlay-frame">
        ${ctx.renderStage()}
        ${next === nothing ? nothing : html`<div class="steppy-overlay-end">${next}</div>`}
      </div>
      <div class="steppy-chrome">
        ${renderProgress(ctx)} ${renderPrev(ctx)} ${renderNext(ctx)} ${renderRestart(ctx)}
        ${renderLocaleSelect(ctx)} ${renderLayoutSelect(ctx)} ${renderTemplateSwitcher(ctx)}
      </div>
      ${renderDone(ctx)}
    </div>
  `;
}

export const styles = css`
  .steppy-tpl-overlay .steppy-seg {
    margin-left: auto;
  }
  /* The end card and the last capture share one grid cell: the card covers the
     capture, and a capture shorter than the card (a phone) lets the cell grow
     instead of cutting the card off. */
  .steppy-overlay-frame {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    align-items: start;
    isolation: isolate;
  }
  .steppy-overlay-frame > * {
    grid-area: 1 / 1;
  }
  .steppy-overlay-end {
    align-self: stretch;
    display: flex;
    align-items: center;
    justify-content: center;
    box-sizing: border-box;
    padding: 16px;
    border-radius: 8px;
    background: rgba(31, 29, 26, 0.6);
    /* Above the cursor, the hotspot and the toast of the stage. */
    z-index: 8;
  }
  /* Sticky keeps the card on screen over a capture taller than the viewport. */
  .steppy-overlay-end .steppy-next-guides {
    position: sticky;
    top: 16px;
    bottom: 16px;
    max-width: 440px;
    padding: 18px;
    border-radius: 10px;
    background: var(--steppy-bg);
    box-shadow: 0 12px 32px rgba(31, 29, 26, 0.3);
  }
`;
