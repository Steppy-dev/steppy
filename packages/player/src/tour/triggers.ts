/**
 * Turns what the user does *in the app* into engine events: document-level
 * capture listeners that never stop or alter the app's own events — with one
 * opt-in exception, below.
 *
 * - A click whose path holds the current step's test-id advances a ``click``
 *   step — also before that step shows (still waiting for its element, the
 *   fallback, lost or paused); a click on a *later* step's target jumps there
 *   (performed when that step is itself a click step). The resume record is
 *   written synchronously, before any navigation the click may cause; the
 *   engine is told on the next task so the app's handlers run first. That
 *   report is about the clicked step, not about the moment: it carries the
 *   token current when it is sent, as long as the tour is still on that step
 *   and these listeners still belong to the run (a step that showed in
 *   between bumped the token, and must not void the click).
 * - ``input`` / ``change`` on an ``input`` step's target enable Next / commit.
 * - Any interaction outside the overlay arms a ``change`` step's watcher.
 * - Escape dismisses the tour unless the app is using it (a dialog, an open
 *   popup, ``preventDefault``, an IME composition).
 * - On an information step (a targeted ``manual`` step) whose ``targetClick``
 *   (else the host's ``infoTargetClick``) is ``next`` or ``block``, a window
 *   capture listener — ahead of every handler the app puts on the element or
 *   the document — swallows the presses and the click on the target: ``next``
 *   advances once, ``block`` does nothing. The swallowed element stays
 *   swallowed for a double click's length after it advanced, so a double click
 *   neither skips two steps nor reaches the app. ``touchstart`` is left alone:
 *   cancelling it would cancel the click itself. Enter / Space on a focused
 *   button arrive as a click, so they are covered.
 *
 * Events whose path goes through the overlay are its own UI and are ignored.
 * Untrusted (scripted) events count like trusted ones: the CI replay clicks
 * with synthetic events.
 */

import type { TargetClickMode } from './contract.js';
import type { EngineEvent, EngineState } from './engine.js';
import type { TourStep } from './validate.js';
import { isExpanded, readFieldValue } from './signature.js';

export interface TriggerContext {
  host: HTMLElement;
  attr: string;
  state(): EngineState;
  dispatch(e: EngineEvent): void;
  /** The current step's resolved target. */
  target(): Element | null;
  /** Called synchronously when a click advances or jumps: persist the next step. */
  persistAhead(fromIndex: number): void;
  /** Any interaction outside the overlay (arms ``change`` watchers). */
  interacted(): void;
  /** A ``change`` event or a document click: re-check a ``change`` step. */
  tick(): void;
  defer(cb: () => void, ms?: number): void;
  /** The host's ``infoTargetClick``: what a step whose file says nothing does. */
  infoTargetClick(): TargetClickMode;
  now(): number;
}

/** Presses that make up a click; swallowed with it so a component opening on ``mousedown`` stays shut. */
const PRESS_EVENTS = ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click', 'dblclick', 'auxclick'] as const;
/** How long the element of a click that advanced stays swallowed: a double click's second half. */
export const TARGET_CLICK_HOLD_MS = 500;

/** An app dialog: Escape inside one is the app's, and a centred bubble moves off an open one. */
export const APP_DIALOG = 'dialog,[role=dialog],[role=alertdialog],[aria-modal="true"]';

function appPath(e: Event, host: HTMLElement): Element[] | null {
  const path = e.composedPath().slice(0, 64);
  if (path.includes(host)) return null;
  return path.filter((n): n is Element => n instanceof Element);
}

/** An Escape that is the user's to give us: not handled, not composing, and not aimed at an app dialog or popup. */
export function isFreeEscape(k: KeyboardEvent, host: HTMLElement): boolean {
  if (k.key !== 'Escape' || k.defaultPrevented || k.isComposing) return false;
  const path = k.composedPath();
  const appElements = path.slice(path.indexOf(host) + 1).filter((n): n is Element => n instanceof Element);
  return !appElements.some((el) => el.matches(`${APP_DIALOG},[aria-expanded="true"]`));
}

export function attachTriggers(ctx: TriggerContext): () => void {
  const { host, attr } = ctx;
  // Cleared on detach: a report deferred before the run ended must not reach the next one.
  let attached = true;
  const current = (): { s: EngineState; step: TourStep } | null => {
    const s = ctx.state();
    if (!s.loaded || s.phase === 'idle' || s.phase === 'loading' || s.phase === 'entering') return null;
    return { s, step: s.loaded.tour.steps[s.index]! };
  };

  /** Tell the engine on the next task, if it is still on step ``index``; the reducer judges the phase. */
  const report = (index: number, event: (token: number) => EngineEvent) =>
    ctx.defer(() => {
      const s = ctx.state();
      if (attached && s.loaded && s.index === index) ctx.dispatch(event(s.token));
    });

  const onClick = (e: Event) => {
    const path = appPath(e, host);
    if (!path) return;
    ctx.interacted();
    ctx.tick();
    const cur = current();
    if (!cur) return;
    const { s, step } = cur;
    const ids = new Set(path.map((el) => el.getAttribute(attr)).filter((v): v is string => v !== null));
    if (step.advance === 'click' && step.target !== null && ids.has(step.target)) {
      ctx.persistAhead(s.index);
      report(s.index, (token) => ({ type: 'TRIGGER', token, kind: 'click' }));
      return;
    }
    const steps = s.loaded!.tour.steps;
    const to = steps.findIndex((st, j) => j > s.index && s.loaded!.applicable[j] && st.target !== null && ids.has(st.target));
    if (to === -1) return;
    const performed = steps[to]!.advance === 'click';
    if (performed) ctx.persistAhead(to);
    report(s.index, (token) => ({ type: 'JUMP', token, to, performed }));
  };

  const inTarget = (e: Event): boolean => {
    const t = ctx.target();
    return t !== null && e.composedPath().includes(t);
  };

  const onInput = (e: Event) => {
    if (!appPath(e, host)) return;
    ctx.interacted();
    const cur = current();
    if (cur?.s.phase === 'showing' && cur.step.advance === 'input' && inTarget(e)) {
      ctx.dispatch({ type: 'FIELD', token: cur.s.token, nonEmpty: readFieldValue(ctx.target()!).trim() !== '' });
    }
  };

  const onChange = (e: Event) => {
    if (!appPath(e, host)) return;
    ctx.interacted();
    ctx.tick();
    const cur = current();
    if (cur?.s.phase === 'showing' && cur.step.advance === 'input' && inTarget(e)) {
      const token = cur.s.token;
      if (readFieldValue(ctx.target()!).trim() !== '') ctx.defer(() => ctx.dispatch({ type: 'TRIGGER', token, kind: 'input-commit' }));
    }
  };

  const onPress = (e: Event) => {
    if (appPath(e, host)) ctx.interacted();
  };

  const onEscape = (e: Event) => {
    if (!current() || !isFreeEscape(e as KeyboardEvent, host)) return;
    // Only a target still in the page counts: one inside a dialog the app has
    // since closed is detached, and Escape is the user's again.
    const target = ctx.target();
    if (target?.isConnected && (target.closest(APP_DIALOG) || isExpanded(target))) return;
    ctx.dispatch({ type: 'DISMISS', via: 'escape' });
  };

  // The element whose click advanced, swallowed until the hold runs out (even past the tour's end).
  let spent: { el: Element; at: number } | null = null;
  const onTargetPress = (e: Event) => {
    if (!appPath(e, host)) return;
    const path = e.composedPath();
    if (spent) {
      if (ctx.now() - spent.at >= TARGET_CLICK_HOLD_MS) spent = null;
      else if (path.includes(spent.el)) {
        e.preventDefault();
        e.stopImmediatePropagation();
        return;
      }
    }
    const cur = current();
    if (!cur || cur.s.phase !== 'showing' || cur.step.advance !== 'manual' || cur.step.target === null) return;
    const mode = cur.step.targetClick ?? ctx.infoTargetClick();
    const target = ctx.target();
    // Anything else (an unknown value set on the host) is ``pass``.
    if ((mode !== 'next' && mode !== 'block') || target === null || !path.includes(target)) return;
    // ``mousedown``'s default is focus; the others' defaults are harmless but cancelled alike.
    e.preventDefault();
    e.stopImmediatePropagation();
    if (e.type !== 'click' || mode !== 'next') return;
    spent = { el: target, at: ctx.now() };
    ctx.dispatch({ type: 'NEXT', token: cur.s.token });
  };

  const opts = { capture: true };
  for (const type of PRESS_EVENTS) window.addEventListener(type, onTargetPress, opts);
  document.addEventListener('click', onClick, opts);
  document.addEventListener('input', onInput, opts);
  document.addEventListener('change', onChange, opts);
  document.addEventListener('pointerdown', onPress, opts);
  document.addEventListener('mousedown', onPress, opts);
  document.addEventListener('keydown', onPress, opts);
  window.addEventListener('keydown', onEscape);
  return () => {
    attached = false;
    document.removeEventListener('click', onClick, opts);
    document.removeEventListener('input', onInput, opts);
    document.removeEventListener('change', onChange, opts);
    document.removeEventListener('pointerdown', onPress, opts);
    document.removeEventListener('mousedown', onPress, opts);
    document.removeEventListener('keydown', onPress, opts);
    window.removeEventListener('keydown', onEscape);
    const off = () => {
      for (const type of PRESS_EVENTS) window.removeEventListener(type, onTargetPress, opts);
    };
    // The last step's click ended the tour: its double click's second half is still swallowed.
    const left = spent ? TARGET_CLICK_HOLD_MS - (ctx.now() - spent.at) : 0;
    if (left > 0) ctx.defer(off, left);
    else off();
  };
}

/**
 * Watches a ``change`` step: the value signature is sampled until the user
 * first interacts (so a label the app fills in asynchronously is not taken
 * for a change), then any difference — ignored while a popup is open, since
 * the signature of an open dropdown is not a choice — advances the step.
 */
export function watchChange(
  target: Element,
  signature: (el: Element) => string,
  onChange: () => void,
  schedule: { raf(cb: () => void): number; setInterval(cb: () => void, ms: number): number; clearInterval(id: number): void },
): { arm(): void; tick(): void; stop(): void } {
  let base = signature(target);
  let armed = false;
  let stopped = false;
  let pending = false;
  const tick = () => {
    pending = false;
    if (stopped || isExpanded(target)) return;
    const sig = signature(target);
    if (!armed) {
      base = sig;
      return;
    }
    if (sig !== base) {
      stopped = true;
      cleanup();
      onChange();
    }
  };
  const soon = () => {
    if (!pending && !stopped) {
      pending = true;
      schedule.raf(tick);
    }
  };
  const observer = new MutationObserver(soon);
  observer.observe(target, { attributes: true, characterData: true, childList: true, subtree: true });
  const poll = schedule.setInterval(tick, 300);
  const cleanup = () => {
    observer.disconnect();
    schedule.clearInterval(poll);
  };
  return {
    arm() {
      armed = true;
    },
    tick: soon,
    stop() {
      stopped = true;
      cleanup();
    },
  };
}
