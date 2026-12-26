"""Parser for Markdown scenario files."""

import json
import re
import yaml
from pathlib import Path
from typing import Any, Optional

import frontmatter
from pydantic import ValidationError

from .assertions import ASSERTION_FORMS, split_top_level
from .masks import DUPLICATE_HINT, inline_yaml, quote_front_matter, quote_items
from .models import Scenario, Step
from .next_guides import closest_slug


class ParseError(Exception):
    """Raised when a scenario file cannot be parsed."""

    pass


def parse_scenario_file(file_path: Path) -> Scenario:
    """
    Parse a scenario Markdown file into a Scenario model.

    Args:
        file_path: Path to the .md scenario file.

    Returns:
        Parsed and validated Scenario instance.

    Raises:
        ParseError: If the file cannot be parsed or is invalid.
    """
    if not file_path.exists():
        raise ParseError(f"Scenario file not found: {file_path}")

    try:
        post = _load_frontmatter(file_path.read_text(encoding="utf-8"))
    except Exception as e:
        raise ParseError(f"Failed to read scenario file {file_path}: {e}")

    # Extract frontmatter metadata
    metadata = dict(post.metadata)
    if not metadata.get("title"):
        raise ParseError(f"Scenario {file_path} is missing required 'title' in frontmatter")

    # Parse steps from the body
    body = post.content
    steps = _parse_steps(body, file_path)

    # Create slug from filename (e.g., "cross--order-lifecycle.md" → "cross--order-lifecycle")
    slug = file_path.stem

    # Build scenario
    try:
        scenario = Scenario(**metadata, steps=steps, file_path=file_path, slug=slug)
    except ValidationError as e:
        error_msg = f"Scenario validation failed for {file_path}:\n\n"
        for error in e.errors():
            field = " -> ".join(str(x) for x in error["loc"])
            msg = error["msg"]
            error_msg += f"  Field '{field}': {msg}\n"
        error_msg += "\nHint: Check the scenario frontmatter and step definitions."
        raise ParseError(error_msg)

    return scenario


#: ``key: value`` on one line, optionally a list item. The key is a plain
#: identifier, so prose that merely contains a colon is never taken for one.
_KEY_VALUE_LINE = re.compile(r"^(?P<lead>[ \t]*(?:-[ \t]+)?)(?P<key>[A-Za-z0-9_][\w.-]*):[ \t]+(?P<value>\S.*?)[ \t]*$")

#: First characters that make a YAML value something other than a plain scalar.
_NOT_PLAIN = tuple("\"'[{|>&*!%@`#")

#: A frontmatter header: the opening fence, the YAML, the closing fence.
_FRONTMATTER = re.compile(r"\A(﻿?---[ \t]*\r?\n)(.*?)(\r?\n---[ \t]*(?:\r?\n|\Z))", re.DOTALL)


def _quote_colon_scalars(text: str) -> str:
    """Double-quote the unquoted values YAML rejects for holding ``": "``.

    French typography puts a space before a colon (``title: Segment : choix``),
    and a plain YAML scalar can neither contain ``": "`` nor end with ``:``, so
    such a line fails with "mapping values are not allowed here". Only those
    values are rewritten, as JSON strings (a valid YAML double-quoted scalar, so
    the text is kept exactly). A value holding `` #`` is left alone, because its
    comment cannot be told apart from its text. Callers use this only to retry
    text that already failed to parse, so valid YAML is never touched.
    """
    out = []
    for line in text.split("\n"):
        cr = "\r" if line.endswith("\r") else ""
        m = _KEY_VALUE_LINE.match(line.removesuffix("\r"))
        if m:
            value = m.group("value")
            if not value.startswith(_NOT_PLAIN) and " #" not in value and (": " in value or value.endswith(":")):
                line = f"{m.group('lead')}{m.group('key')}: {json.dumps(value, ensure_ascii=False)}{cr}"
        out.append(line)
    return "\n".join(out)


#: The assertion heads (``toast``, ``not-url-contains``, …), longest first so a
#: head never matches as the prefix of a longer one.
_ASSERTION_HEADS = sorted(
    {m for form in ASSERTION_FORMS for m in re.findall(r"([a-z-]+)\(", form)}, key=len, reverse=True
)

#: An ``expect:`` entry written bare: ``- toast("…")`` as a list item, or
#: ``check: toast("…")`` inside the dict form. A trailing comment does not match.
_ASSERTION_ITEM = re.compile(
    r"^(?P<lead>[ \t]*(?:-[ \t]+)?)(?P<key>check:[ \t]+)?(?P<value>(?:"
    + "|".join(re.escape(h) for h in _ASSERTION_HEADS)
    + r")\(.*\))[ \t]*$"
)


def _quote_assertion_items(text: str) -> str:
    """Double-quote the bare assertions of a nested ``expect:`` block.

    ``- toast("Segment : créé")`` is valid YAML, and wrong: the ``" : "`` makes
    it a one-key mapping, so the colon retry of :func:`_safe_load_lenient` never
    runs and the step fails later as "Input should be a valid string". This runs
    before the YAML load instead. An assertion is one line and its own grammar
    has no YAML escapes, so as a JSON string it reads back exactly as written,
    colon or not.
    """
    out = []
    for line in text.split("\n"):
        cr = "\r" if line.endswith("\r") else ""
        m = _ASSERTION_ITEM.match(line.removesuffix("\r"))
        if m and (m.group("key") or m.group("lead").strip() == "-"):
            line = f"{m.group('lead')}{m.group('key') or ''}{json.dumps(m.group('value'), ensure_ascii=False)}{cr}"
        out.append(line)
    return "\n".join(out)


def _quote_assertion_flow(value: str) -> str:
    """:func:`_quote_assertion_items` for the inline ``- expect: [a, b]`` form."""
    items = split_top_level(value[1:-1])
    quoted = []
    for item in items:
        bare = item.strip()
        if _ASSERTION_ITEM.match(bare) and not bare.startswith("-"):
            bare = json.dumps(bare, ensure_ascii=False)
        quoted.append(bare)
    return "[" + ", ".join(quoted) + "]"


def _safe_load_lenient(text: str) -> Any:
    """``yaml.safe_load``, retried once through :func:`_quote_colon_scalars`.

    When the retry fails as well, the original error is raised: it points at
    what the author wrote, not at the rewritten text.
    """
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as original:
        repaired = _quote_colon_scalars(text)
        if repaired == text:
            raise
        try:
            return yaml.safe_load(repaired)
        except yaml.YAMLError:
            raise original from None


def _load_frontmatter(text: str) -> frontmatter.Post:
    """Load a scenario's frontmatter, tolerating French ``Segment : …`` values.

    Only the ``---`` header is repaired (see :func:`_quote_colon_scalars`); the
    body is Markdown and stays as written. A top-level ``mask:`` is made ready
    for YAML first, because an attribute selector reads as a list
    (:mod:`steppy.masks`).
    """
    m = _FRONTMATTER.match(text)
    if m:
        header = quote_front_matter(m.group(2))
        if header != m.group(2):
            text = m.group(1) + header + m.group(3) + text[m.end() :]
            m = _FRONTMATTER.match(text)
    try:
        return frontmatter.loads(text)
    except yaml.YAMLError as original:
        if not m:
            raise
        repaired = _quote_colon_scalars(m.group(2))
        if repaired == m.group(2):
            raise
        try:
            return frontmatter.loads(m.group(1) + repaired + m.group(3) + text[m.end() :])
        except yaml.YAMLError:
            raise original from None


def validate_scenario_roles(scenario: Scenario, configured_roles: set[str]) -> list[str]:
    """Return human-readable errors for role references not in configured_roles.

    Checks both step.role and step.screenshot (when it is a string role,
    excluding the "all" sentinel and bool/None values). The "all" value
    means "every role" and is always accepted regardless of config.
    """
    errors: list[str] = []
    available = ", ".join(sorted(configured_roles)) or "<none>"

    for step in scenario.steps:
        step_label = f"step {step.step_number}" if step.step_number is not None else "step"

        if step.role and step.role not in configured_roles:
            errors.append(f"{step_label}: unknown role '{step.role}'. Available roles: {available}")

        if isinstance(step.screenshot, str) and step.screenshot != "all" and step.screenshot not in configured_roles:
            errors.append(f"{step_label}: unknown screenshot role '{step.screenshot}'. Available roles: {available}")

    return errors


def validate_scenario_layouts(scenario: Scenario, configured_layouts: set[str]) -> list[str]:
    """Return human-readable errors for `scenario.layouts` / `step.layouts`
    entries not in ``configured_layouts`` (the keys of ``config.screenshot.layouts``).

    No-op when neither the scenario nor any step declares `layouts`. When
    `configured_layouts` is empty, any layout reference is rejected with a hint
    that points to the config block."""
    errors: list[str] = []
    available = ", ".join(sorted(configured_layouts)) or "<none configured>"

    for layout in scenario.layouts or []:
        if layout not in configured_layouts:
            errors.append(
                f"scenario: unknown layout '{layout}'. "
                f"Available layouts: {available}. "
                f"Declare layouts under `screenshot.layouts` in config.yaml."
            )

    for step in scenario.steps:
        if not step.layouts:
            continue
        step_label = f"step {step.step_number}" if step.step_number is not None else "step"
        for layout in step.layouts:
            if layout not in configured_layouts:
                errors.append(
                    f"{step_label}: unknown layout '{layout}'. "
                    f"Available layouts: {available}. "
                    f"Declare layouts under `screenshot.layouts` in config.yaml."
                )

    return errors


def validate_scenario_next(scenario: Scenario, known_slugs: set[str]) -> list[str]:
    """Return human-readable errors for ``next`` entries that lead nowhere.

    ``known_slugs`` are the scenarios on disk (``next_guides.scenario_slugs_in``),
    not the ones a command selected: narrowing a run with ``--tag`` must not turn
    a good link into a broken one. A loop (A → B → A) is fine — these are
    suggestions, not an order — but a scenario suggesting itself is a mistake.
    """
    errors: list[str] = []
    for entry in scenario.next or []:
        if entry.scenario is None:
            continue
        if entry.scenario == scenario.slug:
            errors.append(f"next: '{entry.scenario}' points to this scenario itself")
        elif entry.scenario not in known_slugs:
            close = closest_slug(entry.scenario, known_slugs - {scenario.slug})
            hint = f" Did you mean '{close}'?" if close else ""
            errors.append(f"next: unknown scenario '{entry.scenario}'.{hint}")
    return errors


# ── Selector lint (FLAWS §6.3) ────────────────────────────────────────────────
# Static, browser-free heuristics that flag brittle selectors. These are
# *warnings*, never errors: they never change `validate`'s exit code — the point
# is to nudge authors toward stable `data-testid`/role locators, not to block.

# Positional pseudo-classes couple a selector to sibling order — the first thing
# to break when markup is reordered.
_POSITIONAL_RE = re.compile(
    r":(?:nth-child|nth-of-type|nth-last-child|nth-last-of-type|"
    r"first-child|last-child|first-of-type|last-of-type|only-child)\b",
    re.IGNORECASE,
)
# Playwright's text engine ties a selector to visible copy — breaks on i18n and
# wording changes.
_TEXT_COUPLED_RE = re.compile(r":has-text\(|>>\s*text=|(?:^|\s)text=", re.IGNORECASE)
# More than this many descendant hops is a fragile deep chain.
_MAX_DESCENDANT_HOPS = 3


def _count_top_level_parts(selector: str) -> int:
    """Count the selector parts separated by combinators at bracket/paren depth 0.

    Whitespace **and** the ``>`` / ``+`` / ``~`` combinators are all separators;
    runs of them collapse to a single boundary (so ``div > span`` is 2 parts, not
    3, and ``div>span`` is also 2). Anything inside ``[...]`` / ``(...)`` is
    ignored, so ``[data-testid~="x"]`` and ``:nth-child(2n+1)`` — whose ``~`` / ``+``
    live inside brackets/parens — don't inflate the count.
    """
    depth = 0
    parts = 0
    in_sep = True  # leading position acts like a preceding separator
    for ch in selector.strip():
        if depth == 0 and (ch.isspace() or ch in ">+~"):
            in_sep = True
            continue
        if in_sep:
            parts += 1
            in_sep = False
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
    return parts


def _lint_one_selector(selector: str) -> list[str]:
    """Return brittleness warnings for a single CSS/Playwright selector string."""
    reasons: list[str] = []
    if _POSITIONAL_RE.search(selector):
        reasons.append("positional pseudo-class (breaks when siblings reorder)")
    if _TEXT_COUPLED_RE.search(selector):
        reasons.append("text-coupled selector (breaks on i18n/wording changes)")
    parts = _count_top_level_parts(selector)
    if parts - 1 > _MAX_DESCENDANT_HOPS:
        reasons.append(f"deep descendant chain ({parts} parts)")
    elif parts >= 2 and not any(c in selector for c in ".#["):
        # A multi-part chain of bare tags/combinators with no data-testid, class,
        # or id anchor rides entirely on document shape.
        reasons.append("structure-only selector (no data-testid/class/id anchor; breaks when markup changes)")
    return reasons


def lint_scenario_selectors(scenario: Scenario) -> list[str]:
    """Return brittleness *warnings* for the selectors a scenario's steps use.

    Inspects every author-written CSS surface that flows verbatim into a generated
    locator call: ``step.selector``, ``step.within``, the ``guide-cursor.target``
    override, the ``from.selector`` of a ``capture from.type=dom`` step, and the
    masks of the front matter and of each step (a mask that stops matching fails
    no test, it only stops masking).
    ``navigate``'s ``target`` is intentionally excluded — it is a URL, not a
    selector. Every warning ends with the same nudge toward stable locators.
    Callers print these as warnings and must NOT fail on them (FLAWS §6.3).
    """
    warnings: list[str] = []
    for selector in scenario.mask or []:
        warnings += _selector_warnings("scenario", "mask", selector)
    for step in scenario.steps:
        step_label = f"step {step.step_number}" if step.step_number is not None else "step"
        fields: list[tuple[str, Any]] = [
            ("selector", step.selector),
            ("within", step.within),
        ]
        if step.guide_cursor is not None:
            fields.append(("guide-cursor.target", step.guide_cursor.target))
        if isinstance(step.from_, dict):
            fields.append(("from.selector", step.from_.get("selector")))
        fields.extend(("mask", selector) for selector in step.mask or [])
        for field_name, selector in fields:
            if not selector or not isinstance(selector, str):
                continue
            warnings += _selector_warnings(step_label, field_name, selector)
    return warnings


def _selector_warnings(where: str, field_name: str, selector: str) -> list[str]:
    return [
        f"{where}: brittle {field_name} '{selector}' — {reason}; prefer a data-testid or role-based locator"
        for reason in _lint_one_selector(selector)
    ]


#: Above this, a scenario ``timeout:`` reads like a whole-test limit (ms).
_SCENARIO_TIMEOUT_WARN_MS = 60_000


def lint_scenario_timeout(scenario: Scenario) -> list[str]:
    """Return a *warning* when the scenario ``timeout:`` is large.

    Since 0.3.0 that value is the default timeout of **every step** (it did
    nothing before), but it reads like a limit for the whole test, so projects
    set minutes — and then every failing step waits that long. Callers print
    these as warnings and must NOT fail on them (FLAWS §6.3).
    """
    timeout = scenario.timeout
    if timeout is None or timeout <= _SCENARIO_TIMEOUT_WARN_MS:
        return []
    return [
        f"timeout: {timeout} applies to every step, not to the whole scenario, so a failing step "
        f"waits up to {timeout / 1000:g}s; set timeout: on the slow steps instead"
    ]


def lint_exclusive_groups(scenarios: list[Scenario]) -> list[str]:
    """Return *warnings* for exclusion groups with a single member.

    The one cross-scenario validator here — ``validate_scenario_roles`` and
    ``validate_scenario_layouts`` each judge one file, but a group only means
    anything relative to the others.

    A typo (``stripe-sandbox`` on one file, ``stripe-sandbx`` on another) is legal
    on both, produces two one-member groups, and silently serialises nothing —
    the *dangerous* direction, since the constraint evaporates rather than
    over-applying. It cannot be an error, because narrowing a selection with
    ``--tag`` legitimately leaves a group with one member. Callers print these as
    warnings and must NOT fail on them (FLAWS §6.3).
    """
    members: dict[str, list[str]] = {}
    for scenario in scenarios:
        if scenario.exclusive:
            members.setdefault(scenario.exclusive, []).append(scenario.slug or "?")
    return [
        f"exclusion group '{group}' has a single member ({slugs[0]}) — typo? A group of one serialises nothing."
        for group, slugs in sorted(members.items())
        if len(slugs) == 1
    ]


def lint_next_targets(scenarios: list[Scenario], tours_default: Optional[bool]) -> list[str]:
    """Return *warnings* for ``next`` entries whose target produces nothing to show.

    ``tours_default`` is ``config.tours.default``, or ``None`` when in-app tours
    are off. "Has a guide" is what the scenario says about itself (a
    ``user-guide-*`` tag or ``guide.enabled``); ``steppy build`` knows which
    guides a site really contains and warns on its own terms. Callers print these
    as warnings and must NOT fail on them (FLAWS §6.3).
    """
    by_slug = {s.slug: s for s in scenarios}
    warnings: list[str] = []
    for scenario in scenarios:
        for entry in scenario.next or []:
            target = by_slug.get(entry.scenario) if entry.scenario else None
            if target is None:
                continue
            has_guide = target.guide.enabled or any(tag.startswith("user-guide-") for tag in target.tags)
            has_tour = tours_default is not None and target.tour_opted_in(tours_default)
            if not has_guide and not has_tour:
                warnings.append(
                    f"{scenario.slug}: next: '{entry.scenario}' has neither a guide nor an in-app tour, "
                    "so nothing will propose it"
                )
    return warnings


def _parse_steps(body: str, file_path: Path) -> list[Step]:
    """
    Parse steps from the scenario body.

    Each step is an H3 heading (###) followed by a YAML-like list of key-value pairs.
    """
    steps = []

    # Split body into step sections using ### headers
    # Pattern: ### followed by optional number and period, then the title
    step_pattern = re.compile(r"^###\s+(?:\d+\.\s+)?(.+)$", re.MULTILINE)
    # The heading's own number ("16", "17b"), kept apart from the title and the
    # position: diagnostics print it so a warning can be found by its heading.
    label_pattern = re.compile(r"###\s+(\d+[A-Za-z]?)\.\s")

    matches = list(step_pattern.finditer(body))

    if not matches:
        # No steps found in body - this is valid (empty scenario)
        return steps

    for i, match in enumerate(matches):
        step_title = match.group(1).strip()
        step_number = i + 1

        # Extract the content between this heading and the next (or end of file)
        start_pos = match.end()
        end_pos = matches[i + 1].start() if i + 1 < len(matches) else len(body)
        step_content = body[start_pos:end_pos].strip()

        # Parse the step content as YAML-like key-value pairs
        try:
            step_data = _parse_step_content(step_content, step_title, file_path)
            step_data["step_number"] = step_number
            step_data["step_title"] = step_title
            label = label_pattern.match(match.group(0))
            if label:
                step_data["step_label"] = label.group(1)

            step = Step(**step_data)
            steps.append(step)
        except Exception as e:
            raise ParseError(f"Failed to parse step {step_number} ('{step_title}') in {file_path}: {e}")

    return steps


def _collect_indented_lines(lines: list[str], start: int) -> list[str]:
    """Collect a contiguous run of indented lines starting at ``lines[start]``.

    Stops at the first non-indented line (i.e. the next sibling step field at
    column 0, or end of content). Indented lines that themselves start with
    ``- `` are included — those are YAML list children of the parent key, not
    sibling step fields. Empty lines also break the run, mirroring the
    original parser semantics.
    """
    collected: list[str] = []
    j = start
    while j < len(lines):
        next_line = lines[j]
        if next_line and (next_line.startswith("  ") or next_line.startswith("\t")):
            collected.append(next_line)
            j += 1
        else:
            break
    return collected


def _structured_step_keys() -> frozenset[str]:
    """Author-facing step keys whose value is a list, dict or nested model.

    Only these may be written as a YAML *flow* collection (``[a, b]`` /
    ``{k: v}``) on the ``- key:`` line itself. The restriction is not fussiness:
    a bare attribute selector is indistinguishable from a flow sequence, and
    ``- selector: [data-testid="row"]`` is how 2 981 steps across the live
    projects are written. Parsing every bracketed value as YAML would turn each
    of them into a one-element list.

    Derived from the model so a new list-valued field works without editing the
    parser — and so a field that changes type cannot leave a stale entry here.

    ``mask`` is the one list-valued field left out: its entries are selectors, so
    :mod:`steppy.masks` reads its text, where ``[…]`` is a list only when every
    entry in it is quoted.
    """
    keys: set[str] = set()
    for name, field in Step.model_fields.items():
        if name == "mask":
            continue
        annotation = str(field.annotation)
        nested_model = "GuideText" in annotation or "GuideCursor" in annotation
        if "list[" in annotation or "dict[" in annotation or nested_model:
            keys.add(field.alias or name)
    return frozenset(keys)


#: Computed once: ``Step.model_fields`` does not change at run time.
_STRUCTURED_STEP_KEYS = _structured_step_keys()


def _parse_inline_mask(value: str) -> Any:
    """A step's one-line ``- mask:`` value: YAML's reading where it decides, else the text."""
    text = inline_yaml(value)
    if text is not None:
        try:
            return yaml.safe_load(text)
        except yaml.YAMLError:
            pass
    # ``"[data-testid="iban"]"``: quoted the step grammar's way, where the outer
    # quotes go and nothing between them is escaped.
    if len(value) > 1 and value[0] in "\"'" and value[-1] == value[0]:
        return value[1:-1]
    return value


def _parse_step_content(content: str, step_title: str, file_path: Path) -> dict[str, Any]:
    """
    Parse the YAML-like key-value list under a step heading.

    Format:
    - key: value
    - key: value
    - multi-line-key:
      nested: value
      nested2: value
    """
    step_data = {}

    # Split into lines and process
    lines = content.split("\n")
    i = 0

    while i < len(lines):
        line = lines[i]

        # Skip empty lines
        if not line.strip():
            i += 1
            continue

        # A non-blank, non-indented line that isn't a "- " bullet is a
        # malformed step field (e.g. "* click:", "-click:", stray prose).
        # Raising here turns silent field-dropping into a loud, locatable error.
        if not line.strip().startswith("- "):
            raise ParseError(f"Malformed step line (expected '- key: value'): {line.strip()!r}")

        # Remove "- " prefix
        line = line.strip()[2:]

        # A bullet with no colon dropped its field silently before — surface it.
        if ":" not in line:
            raise ParseError(f"Malformed step line (expected '- key: value'): {('- ' + line)!r}")

        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip()

        # A repeated key silently wins, which for a mask means showing what the
        # first one covered.
        if key == "mask" and key in step_data:
            raise ParseError(DUPLICATE_HINT)

        # YAML block scalar indicator (`|`, `|-`, `|+`, `>`, `>-`, `>+`) —
        # the actual value spans the indented lines that follow, and newline
        # handling depends on the indicator. Defer to PyYAML so we get correct
        # multiline strings for `custom` step `code`, multiline `value`, etc.
        # Without this branch the parser would store the literal indicator
        # as the value and silently drop the indented body, producing invalid
        # generated code (a stray `|` character in the test file).
        if value in ("|", "|-", "|+", ">", ">-", ">+"):
            nested_lines = _collect_indented_lines(lines, i + 1)
            if nested_lines:
                try:
                    yaml_text = f"{key}: {value}\n" + "\n".join(nested_lines)
                    parsed = _safe_load_lenient(yaml_text)
                    step_data[key] = parsed[key]
                except (yaml.YAMLError, KeyError, TypeError) as e:
                    raise ParseError(f"Failed to parse block scalar value for '{key}': {e}")
                i = i + 1 + len(nested_lines)
                continue
            # No indented body — fall through and store the indicator literally
            # so validation surfaces the malformed scenario instead of swallowing it.

        # If value is empty, check if next lines are indented (nested dict or list)
        if not value:
            nested_lines = _collect_indented_lines(lines, i + 1)

            if nested_lines:
                # Use PyYAML for any nested block — handles dict children,
                # list children (`- item`), and multi-level structures alike.
                try:
                    nested = "\n".join(nested_lines)
                    if key == "expect":
                        nested = _quote_assertion_items(nested)
                    elif key == "mask":
                        nested = quote_items(nested)
                    yaml_text = f"{key}:\n" + nested
                    parsed = _safe_load_lenient(yaml_text)
                    step_data[key] = parsed[key]
                except (yaml.YAMLError, KeyError, TypeError) as e:
                    raise ParseError(f"Failed to parse nested content for '{key}': {e}")
                i = i + 1 + len(nested_lines)
                continue

        # A mask is a selector before it is YAML (see steppy.masks).
        if key == "mask":
            step_data[key] = _parse_inline_mask(value)
            i += 1
            continue

        # A YAML flow collection on the `- key:` line itself, for the keys whose
        # value is a collection. CLAUDE.md has documented `- layouts: [desktop,
        # mobile]` in five places while the parser stored the literal string
        # "[desktop, mobile]" and validation then rejected it as not-a-list.
        # Restricted to _STRUCTURED_STEP_KEYS because a bare attribute selector
        # is shaped exactly like a flow sequence.
        if key in _STRUCTURED_STEP_KEYS and (
            (value.startswith("[") and value.endswith("]")) or (value.startswith("{") and value.endswith("}"))
        ):
            try:
                if key == "expect" and value.startswith("["):
                    value = _quote_assertion_flow(value)
                step_data[key] = yaml.safe_load(value)
            except yaml.YAMLError as e:
                raise ParseError(f"Failed to parse inline value for '{key}': {e}")
            i += 1
            continue

        # Handle simple key: value — strip surrounding quotes for consistency
        # with the YAML-parsed nested blocks, which strip them too.
        step_data[key] = value.strip('"').strip("'")
        i += 1

    return step_data


def parse_scenarios_from_directory(directory: Path, tag_filter: Optional[list[str]] = None) -> list[Scenario]:
    """
    Parse all scenario files in a directory.

    Args:
        directory: Directory containing .md scenario files.
        tag_filter: Optional list of tags to filter scenarios. Only scenarios with ALL specified tags will be included.

    Returns:
        List of parsed Scenario instances.

    Raises:
        ParseError: If any scenario file fails to parse.
    """
    if not directory.exists():
        raise ParseError(f"Scenarios directory not found: {directory}")

    if not directory.is_dir():
        raise ParseError(f"Not a directory: {directory}")

    scenario_files = sorted(directory.glob("*.md"))

    if not scenario_files:
        return []

    scenarios = []
    for file_path in scenario_files:
        try:
            scenario = parse_scenario_file(file_path)

            # Apply tag filter if specified
            if tag_filter and not scenario.has_all_tags(tag_filter):
                continue

            scenarios.append(scenario)
        except ParseError:
            raise  # Re-raise parse errors
        except Exception as e:
            raise ParseError(f"Unexpected error parsing {file_path}: {e}")

    return scenarios
