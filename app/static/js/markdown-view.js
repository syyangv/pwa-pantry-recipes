/* Paints `logic/markdown.js`'s blocks as DOM, through `el()` only.
 *
 * Every string reaches the page as a text node (`el`'s `text` / string
 * children), so a note body still cannot become markup. The one attribute taken
 * from the note is an `href`, and `logic/markdown.js` has already limited that
 * to http(s). Used for the free-form kitchen-tip notes; recipes keep the
 * verbatim `pre-wrap` body.
 */
import { el } from './dom.js?v=__APP_VERSION__';
import { parseMarkdown } from './logic/markdown.js?v=__APP_VERSION__';

function inlineNodes(tokens) {
  return tokens.map((token) => {
    if (token.type === 'strong') return el('strong', { text: token.text });
    if (token.type === 'em') return el('em', { text: token.text });
    if (token.type === 'code') return el('code', { text: token.text });
    if (token.type === 'link') {
      return token.href
        ? el('a', { href: token.href, rel: 'noopener noreferrer', target: '_blank', text: token.text })
        : token.text;
    }
    return token.text;
  });
}

function listNode(block) {
  return el(
    block.ordered ? 'ol' : 'ul',
    { class: 'md__list' },
    block.items.map((item) =>
      el('li', {}, [...inlineNodes(item.inline), ...item.children.map(listNode)]),
    ),
  );
}

function blockNode(block) {
  if (block.type === 'heading') {
    // Note headings sit under the panel's own `h2`, so `#`/`##` become h3 and
    // deeper ones h4: the page keeps one outline.
    return el(block.level <= 2 ? 'h3' : 'h4', { class: `md__h md__h${block.level}` }, inlineNodes(block.inline));
  }
  if (block.type === 'list') return listNode(block);
  if (block.type === 'quote') return el('blockquote', { class: 'md__quote' }, inlineNodes(block.inline));
  if (block.type === 'rule') return el('hr', { class: 'md__rule' });
  if (block.type === 'code') return el('pre', { class: 'md__code' }, [el('code', { text: block.text })]);
  return el('p', { class: 'md__p' }, inlineNodes(block.inline));
}

/** The note body as Markdown. `role: 'steps'` is kept so the detail view's hooks still find it. */
export function markdownBody(source) {
  return el(
    'div',
    { class: 'steps steps--md', dataset: { role: 'steps', format: 'markdown' } },
    parseMarkdown(source).map(blockNode),
  );
}
