/**
 * Inline template — full-bleed preview with a slim full-width caption bar: the
 * step counter, the current localized description, a mono sub-label, and
 * prev/next. The switchers ride along compactly so the player stays
 * self-contained, but the bar is the only chrome over the preview.
 */

import { css, html, nothing, type TemplateResult } from 'lit';

import {
  renderCounter,
  renderDone,
  renderLayoutSelect,
  renderLocaleSelect,
  renderNext,
  renderNextGuides,
  renderPrev,
  renderTemplateSwitcher,
} from './controls.js';
import { renderInlineMarkdown } from '../ui/markdown.js';
import type { TemplateContext } from './types.js';

export function render(ctx: TemplateContext): TemplateResult {
  const cur =
    ctx.steps.find((s) => s.status === 'current') ?? ctx.steps[ctx.currentIndex - 1];
  // At the end the suggestions take the caption's place in the bar.
  const next = renderNextGuides(ctx);
  const caption = html`<span class="steppy-inline-desc"
      >${renderInlineMarkdown(cur?.description ?? '')}</span
    >
    ${cur?.subLabel ? html`<span class="steppy-inline-sub">${cur.subLabel}</span>` : nothing}`;
  return html`
    <div class="steppy-tpl-inline">
      ${ctx.renderStage()}
      <div class="steppy-inline-bar">
        ${next} ${renderCounter(ctx)} ${next === nothing ? caption : nothing}
        <span class="steppy-inline-controls">
          ${renderTemplateSwitcher(ctx)} ${renderLocaleSelect(ctx)} ${renderLayoutSelect(ctx)}
          ${renderPrev(ctx)} ${renderNext(ctx)}
        </span>
      </div>
      ${renderDone(ctx)}
    </div>
  `;
}

export const styles = css`
  .steppy-tpl-inline {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .steppy-inline-bar {
    display: flex;
    align-items: center;
    gap: 12px;
    flex-wrap: wrap;
    background: var(--steppy-chrome-bg);
    border-radius: 6px;
    padding: 8px 14px;
    font-size: 14px;
  }
  .steppy-inline-bar .steppy-counter {
    font-family: var(--steppy-font-mono);
    font-weight: 600;
    color: var(--steppy-accent);
  }
  .steppy-inline-desc {
    flex: 1 1 240px;
    min-width: 0;
    color: var(--steppy-fg);
  }
  .steppy-inline-sub {
    font-family: var(--steppy-font-mono);
    font-size: 12px;
    color: var(--steppy-muted);
  }
  .steppy-inline-bar .steppy-next-guides {
    flex: 1 1 100%;
    padding: 6px 0;
  }
  .steppy-inline-controls {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    margin-left: auto;
    flex-wrap: wrap;
  }
`;
