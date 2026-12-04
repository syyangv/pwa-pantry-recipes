/* A small, SAFE Markdown subset for the free-form notes (kitchen tips).
 *
 * **PURE, AND IT PRODUCES A TREE, NOT A STRING.** No DOM, no fetch, no
 * `innerHTML` — `dom.js` is textContent-only so that a note body can never
 * become markup (CSP is `script-src 'self'`), and a Markdown renderer that
 * emitted HTML would be the one place that rule is broken. This module returns
 * plain blocks and inline tokens; `views/recipe.js` turns them into nodes with
 * `el()`, so every character of the note still reaches the page as text.
 *
 * **WHY A SUBSET AND NOT A LIBRARY.** The repo has no dependencies and no build
 * step, and the notes it has to render are short hand-written lists, headings
 * and emphasis. Supported: ATX headings, `-`/`*`/`+`/`1.` lists (nested by
 * indent, a tab counts as four spaces), `>` quotes, `---` rules, fenced code,
 * paragraphs; inline `**bold**`, `*italic*`, `` `code` ``, `[text](http…)`, and
 * `[[wikilink]]` / `[[target|alias]]` (shown as its text — the app does not
 * navigate the vault). Anything else is plain text, never dropped: an
 * unrecognised construct is shown as the user wrote it.
 *
 * **LINK TARGETS ARE ALLOW-LISTED.** Only `http:` and `https:` become an
 * `href`; `javascript:` and every other scheme come back as `href: null` and the
 * view prints the text alone.
 */

const FENCE = /^\s*(```|~~~)/;
const HEADING = /^(#{1,6})\s+(.*?)\s*#*\s*$/;
const RULE = /^\s*([-*_])(\s*\1){2,}\s*$/;
const LIST_ITEM = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;
const QUOTE = /^\s*>\s?(.*)$/;

const expandTabs = (line) => line.replace(/\t/g, '    ');

/** `http`/`https` only; anything else has no link. */
export function safeHref(target) {
  const text = String(target || '').trim();
  return /^https?:\/\/\S+$/i.test(text) ? text : null;
}

/**
 * Inline tokens: `{type: 'text'|'strong'|'em'|'code'|'link', text, href?}`.
 * Emphasis is not nested inside emphasis — the tokens are flat, which is enough
 * for the notes this reads and keeps the result trivially renderable.
 */
export function parseInline(source) {
  const text = String(source ?? '');
  const tokens = [];
  const pattern =
    /(`[^`\n]+`)|(\*\*[^*\n]+\*\*)|(__[^_\n]+__)|(\*[^*\s][^*\n]*\*)|(\[\[[^\]\n]+\]\])|(\[[^\]\n]+\]\([^)\s]+\))/g;
  let last = 0;
  let match;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > last) tokens.push({ type: 'text', text: text.slice(last, match.index) });
    const raw = match[0];
    if (match[1]) tokens.push({ type: 'code', text: raw.slice(1, -1) });
    else if (match[2] || match[3]) tokens.push({ type: 'strong', text: raw.slice(2, -2) });
    else if (match[4]) tokens.push({ type: 'em', text: raw.slice(1, -1) });
    else if (match[5]) {
      const inner = raw.slice(2, -2);
      const alias = inner.includes('|') ? inner.slice(inner.indexOf('|') + 1) : inner;
      tokens.push({ type: 'text', text: alias.trim() || inner });
    } else {
      const close = raw.indexOf('](');
      tokens.push({
        type: 'link',
        text: raw.slice(1, close),
        href: safeHref(raw.slice(close + 2, -1)),
      });
    }
    last = match.index + raw.length;
  }
  if (last < text.length) tokens.push({ type: 'text', text: text.slice(last) });
  return tokens;
}

function parseList(lines, start) {
  const first = LIST_ITEM.exec(lines[start]);
  const baseIndent = first[1].length;
  const ordered = /\d/.test(first[2]);
  const items = [];
  let i = start;
  while (i < lines.length) {
    const m = LIST_ITEM.exec(lines[i]);
    if (!m || m[1].length < baseIndent) break;
    if (m[1].length > baseIndent) {
      // A deeper line is a child list of the item above it.
      const child = parseList(lines, i);
      if (items.length) items[items.length - 1].children.push(child.block);
      else items.push({ inline: [], children: [child.block] });
      i = child.next;
      continue;
    }
    items.push({ inline: parseInline(m[3]), children: [] });
    i += 1;
  }
  return { block: { type: 'list', ordered, items }, next: i };
}

/** Blocks: heading / list / quote / rule / code / paragraph. */
export function parseMarkdown(source) {
  const lines = String(source ?? '')
    .replace(/\r\n?/g, '\n')
    .split('\n')
    .map(expandTabs);
  const blocks = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      i += 1;
      continue;
    }
    const fence = FENCE.exec(line);
    if (fence) {
      const body = [];
      i += 1;
      while (i < lines.length && !lines[i].trim().startsWith(fence[1])) {
        body.push(lines[i]);
        i += 1;
      }
      i += 1; // the closing fence; an unclosed one runs to the end, unharmed
      blocks.push({ type: 'code', text: body.join('\n') });
      continue;
    }
    const heading = HEADING.exec(line);
    if (heading) {
      blocks.push({ type: 'heading', level: heading[1].length, inline: parseInline(heading[2]) });
      i += 1;
      continue;
    }
    if (RULE.test(line)) {
      blocks.push({ type: 'rule' });
      i += 1;
      continue;
    }
    if (LIST_ITEM.test(line)) {
      const parsed = parseList(lines, i);
      blocks.push(parsed.block);
      i = parsed.next;
      continue;
    }
    if (QUOTE.test(line)) {
      const body = [];
      while (i < lines.length && QUOTE.test(lines[i])) {
        body.push(QUOTE.exec(lines[i])[1]);
        i += 1;
      }
      blocks.push({ type: 'quote', inline: parseInline(body.join(' ')) });
      continue;
    }
    const body = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !FENCE.test(lines[i]) &&
      !HEADING.test(lines[i]) &&
      !LIST_ITEM.test(lines[i]) &&
      !QUOTE.test(lines[i]) &&
      !RULE.test(lines[i])
    ) {
      body.push(lines[i].trim());
      i += 1;
    }
    blocks.push({ type: 'paragraph', inline: parseInline(body.join(' ')) });
  }
  return blocks;
}
