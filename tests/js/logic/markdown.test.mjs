/* `logic/markdown.js`: the safe Markdown subset for kitchen-tip notes. Pure, so
 * no DOM is involved — the tree it returns is what is asserted on. */
import assert from 'node:assert/strict';
import test from 'node:test';

import { parseInline, parseMarkdown, safeHref } from '../../../app/static/js/logic/markdown.js';

const text = (tokens) => tokens.map((token) => token.text).join('');

test('the real 泡发羊肚菌 shape: a heading, then a list', () => {
  const blocks = parseMarkdown('## 注意事项\n- 第一条\n- 第二条\n');
  assert.deepEqual(blocks.map((block) => block.type), ['heading', 'list']);
  assert.equal(blocks[0].level, 2);
  assert.equal(text(blocks[0].inline), '注意事项');
  assert.equal(blocks[1].items.length, 2);
  assert.equal(blocks[1].ordered, false);
});

test('a tab or four spaces nests a list, two spaces does not need to', () => {
  for (const indent of ['\t', '    ']) {
    const [list] = parseMarkdown(`- a\n${indent}- b\n- c`);
    assert.equal(list.items.length, 2);
    assert.equal(list.items[0].children[0].items.length, 1);
  }
});

test('ordered lists, quotes, rules and fences', () => {
  const blocks = parseMarkdown('1. 先\n2. 后\n\n> 小心\n\n---\n\n```\n- 不是列表\n```');
  assert.deepEqual(blocks.map((b) => b.type), ['list', 'quote', 'rule', 'code']);
  assert.equal(blocks[0].ordered, true);
  assert.equal(blocks[3].text, '- 不是列表');
});

test('inline: bold, italic, code, wikilink alias — flat tokens, text preserved', () => {
  const tokens = parseInline('a **b** *c* `d` [[页面|别名]] e');
  assert.deepEqual(
    tokens.map((t) => t.type),
    ['text', 'strong', 'text', 'em', 'text', 'code', 'text', 'text', 'text'],
  );
  assert.equal(text(tokens), 'a b c d 别名 e');
});

test('only http(s) links get an href; javascript: is text alone', () => {
  assert.equal(safeHref('https://example.com/x'), 'https://example.com/x');
  assert.equal(safeHref('javascript:alert(1)'), null);
  assert.equal(safeHref('data:text/html,hi'), null);
  const [link] = parseInline('[点我](javascript:alert(1))');
  assert.equal(link.type, 'link');
  assert.equal(link.href, null);
});

test('markup in the source stays text: nothing in the tree is HTML', () => {
  const [p] = parseMarkdown('<img src=x onerror=alert(1)> **ok**');
  assert.equal(p.type, 'paragraph');
  assert.ok(text(p.inline).includes('<img src=x onerror=alert(1)>'));
});

test('empty, null and CRLF input do not throw', () => {
  assert.deepEqual(parseMarkdown(''), []);
  assert.deepEqual(parseMarkdown(null), []);
  assert.equal(parseMarkdown('## A\r\n- b\r\n').length, 2);
});

test('an unclosed fence runs to the end without losing text', () => {
  const [code] = parseMarkdown('```\nline1\nline2');
  assert.equal(code.text, 'line1\nline2');
});
