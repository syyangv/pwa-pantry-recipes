/* `logic/ingredient-index.js` — the 食材 tab's grouping, asserted on its own.
 *
 * This is the module with the non-obvious answer, which is why it lives in
 * `logic/` beside `sort.js` and `chip-class.js`: no DOM, no fetch, no storage, no
 * clock, so every rule below is testable without a fake document and a stubbed
 * transport. What the VIEW does with the result is asserted separately in
 * `tests/js/pantry-view.test.mjs`; this file never touches a view.
 *
 * **THE PAYLOAD IS THE APP'S OWN FROZEN DATA.** The Stock Join rows are copied
 * out of `tests/js/provenance.test.mjs`'s `FROZEN_JOIN`, which copied them out of
 * `tests/pantry/test_stock_join.py` and the frozen `Pantry.md` — the real
 * basename hit (`空心菜嫩苗 0.95-1.05 磅` → 83, which is not the name on the line),
 * the real duplicate-name collision (`organic 1% milk` → [90, 116]), the real
 * tier-3 override hits, and a real miss. A fixture invented for this test would
 * not catch a wiring mistake, and the whole claim of this module is that it is
 * wired to what the server publishes.
 */

import assert from 'node:assert/strict';
import { register } from 'node:module';
import test from 'node:test';

register('../app-version-hook.mjs', import.meta.url);

const {
  buildIngredientIndex,
  IN_STOCK,
  OUT_OF_STOCK,
  NAME_FROM_ID,
  NAME_FROM_RECIPE,
  NAME_FROM_STOCK,
} = await import('../../../app/static/js/logic/ingredient-index.js');

/* One slot in the wire shape `app/api/recipes.py`'s `_slot_body` publishes. */
function slot(overrides = {}) {
  return {
    index: 0,
    rawValue: '空心菜',
    parsedName: '空心菜',
    parseMethod: 'name_only',
    matchMethod: 'note_basename',
    matchTier: 4,
    pantryItemId: 83,
    confidence: 0.95,
    candidatesJson: [],
    inStock: true,
    stockJoinState: 'joined',
    isSeasoning: false,
    ...overrides,
  };
}

function recipe(noteName, ingredients, overrides = {}) {
  return {
    noteName,
    notePath: `Hobbies/做饭/Recipes/${noteName}.md`,
    found: 1,
    total: 1,
    lastCooked: null,
    ingredients,
    tools: [],
    ...overrides,
  };
}

/* The real `stockJoin` rows, trimmed to the four shapes that matter here. */
const STOCK_LINES = [
  {
    lineIndex: 360,
    section: '1',
    text: '空心菜嫩苗 0.95-1.05 磅',
    core: '空心菜嫩苗 0.95-1.05 磅',
    stockJoinState: 'joined',
    tier: 2,
    pantryItemIds: [83],
    overrideKey: '空心菜嫩苗 0.95-1.05 磅',
    overrideName: null,
    repairHint: null,
  },
  {
    lineIndex: 372,
    section: '1',
    text: '365 By Whole Foods Market, Organic 1% Milk, 32 Fl Oz',
    core: 'Organic 1% Milk',
    stockJoinState: 'joined',
    tier: 2,
    // The real collision: two catalog rows, one product. §9.13.4 requires BOTH
    // ids, and this module must not collapse them.
    pantryItemIds: [90, 116],
    overrideKey: 'organic 1% milk',
    overrideName: null,
    repairHint: null,
  },
  {
    lineIndex: 511,
    section: '5',
    text: 'Manukora Manuka Honey MGO 50+',
    core: 'Manukora Manuka Honey MGO 50+',
    stockJoinState: 'unresolved',
    tier: 0,
    pantryItemIds: [],
    overrideKey: 'manukora manuka honey mgo 50+',
    overrideName: null,
    repairHint: '在 app/pantry/line_overrides.yaml 的 overrides 里加一行：键写 manukora manuka honey mgo 50+。',
  },
];

const REVISIONS = {
  catalogRevision: 'sha256:1da7ba7e0a28a2f207519e37e218f4c1477e8199669e9ce69f1d5ec88bd8b6a9',
  stockRevision: 'sha256:6a231469ab208483b5dfef0b6720ef46e205b23e21b1d2a50352ddc77dc20aea',
  strict: 0,
  staleMappingCount: 0,
  stockUnjoinedCount: 1,
  skipped: 0,
  recipes: [],
  stockJoin: { lineCount: 3, unjoinedCount: 1, tierCounts: {}, guidance: '', lines: STOCK_LINES },
};

function payload(recipes, overrides = {}) {
  return { ...REVISIONS, recipes, ...overrides };
}

const byId = (index, id) => index.items.find((item) => item.id === id);

/* --- the rules ---------------------------------------------------------- */

test('recipe availability counts only stocked 材料, including slots with no Pantry Item', () => {
  const stockedSeasoning = slot({ isSeasoning: true });
  const missingSeasoning = slot({ isSeasoning: true, inStock: false, pantryItemId: null });
  const unresolved = slot({ pantryItemId: null, inStock: false, matchMethod: 'unresolved' });
  const assumed = slot({ pantryItemId: null, inStock: false, matchMethod: 'staples' });
  const manual = slot({ pantryItemId: 999, inStock: false, matchMethod: 'manual' });
  for (const strict of [0, 1]) {
    const index = buildIngredientIndex(payload([
      recipe('all', [slot(), missingSeasoning], { found: 1, total: 2 }),
      recipe('some', [slot(), unresolved], { found: 1, total: 2 }),
      recipe('none', [unresolved, stockedSeasoning], { found: 1, total: 2 }),
      recipe('no-main', [stockedSeasoning]),
      recipe('assumed-not-stocked', [assumed, manual, stockedSeasoning], { found: 3, total: 3 }),
    ], { strict }));
    assert.deepEqual(byId(index, 83).recipes.map(({ noteName, mainAvailability }) =>
      [noteName, mainAvailability]), [
      ['all', 'all'],
      ['some', 'partial'],
      ['none', 'none'],
      ['no-main', 'not-applicable'],
      ['assumed-not-stocked', 'none'],
    ]);
    // The same recipe has the same result on its Seasoning and manual-item rows.
    assert.equal(byId(index, 999).recipes[0].mainAvailability, 'none');
  }
});

test('a Pantry Item known to both sides uses the stock name without the quantity', () => {
  const index = buildIngredientIndex(
    payload([recipe('拌空心菜', [slot({ parsedName: '空心菜' })])]),
  );
  const item = byId(index, 83);
  // The line says `空心菜嫩苗 0.95-1.05 磅` and the recipe says `空心菜`. The
  // row keeps the distinction between names, not the amount in the raw line.
  assert.equal(item.name, '空心菜嫩苗');
  assert.equal(item.nameFrom, NAME_FROM_STOCK);
  assert.deepEqual(item.otherNames, ['空心菜']);
  assert.equal(item.state, IN_STOCK);
  assert.equal(item.stockLines.length, 1);
  assert.equal(item.stockLines[0].text, '空心菜嫩苗 0.95-1.05 磅');
  assert.equal(item.stockLines[0].tier, 2);
});

test('Pantry labels remove multipack sizes and recipe prefixes but keep name digits', () => {
  const index = buildIngredientIndex(payload([recipe('佐料', [
    slot({ pantryItemId: 83, parsedName: '2 1/2 tbsp Wang Korea 有机甘栗仁' }),
    slot({ pantryItemId: 999, parsedName: 'Manuka Honey MGO 50+' }),
    slot({ pantryItemId: 1000, parsedName: null, rawValue: '12 g' }),
  ])], { stockJoin: { lines: [
    { ...STOCK_LINES[0], text: 'Wang Korea 有机甘栗仁 60g*5 300 克' },
  ] } }));
  assert.equal(byId(index, 83).name, 'Wang Korea 有机甘栗仁');
  assert.deepEqual(byId(index, 83).otherNames, []);
  assert.equal(byId(index, 999).name, 'Manuka Honey MGO 50+');
  assert.equal(byId(index, 1000).name, 'Pantry Item #1000');
});

test('Pantry labels keep the product and variety but omit listing claims and servings', () => {
  const examples = [
    ['Tuk Tuk Go Clear Whey Protein Drink Mix - Mango Sticky Rice - 25g Clear Whey Isolate - Thai Dessert Inspired- Refreshing Flavor - 19 Servings - Post Workout Recovery',
      'Tuk Tuk Go Clear Whey Protein Drink Mix - Mango Sticky Rice'],
    ['Navitas Organics Superfood+ Greens Blend for Detox Support (Moringa + Kale + Wheatgrass), 6.3oz Bag, 30 Servings',
      'Navitas Organics Superfood+ Greens Blend (Moringa + Kale + Wheatgrass)'],
    ['Lifeway Organic Whole Milk Kefir, Peach, 8 Fl Oz, 10g Protein, 12 Live Active Cultures',
      'Lifeway Organic Whole Milk Kefir, Peach'],
    ['Icelandic Provisions Skyr Yogurt, Cold Brew Coffee, 4.4oz | Extra Creamy Whole Milk Yogurt, 11g Protein',
      'Icelandic Provisions Skyr Yogurt, Cold Brew Coffee | Extra Creamy Whole Milk Yogurt'],
    ['Poland Spring Maine Spring Bottled Water - 1 Gallon | Still Bottled Water with Naturally Occurring Minerals & Electrolytes - Pure Crisp Refreshing Hydration',
      'Poland Spring Maine Spring Bottled Water'],
    ['盒马 十蔬米饼 清新黄瓜味 【健康低卡 含膳食纤维】 118 克', '盒马 十蔬米饼 清新黄瓜味'],
    ['Chocolate Crepe (30 servings)', 'Chocolate Crepe'],
    ['365 Whole Foods Market, Organic Broccoli Florets, 16 oz, (Frozen)',
      '365 Whole Foods Market, Organic Broccoli Florets, (Frozen)'],
    ['Organic 1% Milk', 'Organic 1% Milk'],
    ['Organic Valley Fat Free Milk, Ultra Pasteurized, Lactose Free',
      'Organic Valley Fat Free Milk, Ultra Pasteurized, Lactose Free'],
    ['Frozen Chopped Kale', 'Frozen Chopped Kale'],
    ['25g Clear Whey Isolate - Mango Sticky Rice', 'Clear Whey Isolate - Mango Sticky Rice'],
    ['青柠味 【青柠、薄荷】', '青柠味 【青柠、薄荷】'],
    ['空心菜嫩苗', '空心菜嫩苗'],
    ['大头葱 1 把', '大头葱'],
    ['Wang 熟白芝麻 227 克', 'Wang 熟白芝麻'],
  ];
  const lines = examples.map(([text], i) => ({
    ...STOCK_LINES[0], lineIndex: i, text, pantryItemIds: [i + 1],
  }));
  const index = buildIngredientIndex(payload([], { stockJoin: { lines } }));
  for (const [i, [before, after]] of examples.entries()) {
    const item = byId(index, i + 1);
    assert.equal(item.name, after, before);
    assert.equal(item.stockLines[0].text, before, 'the original stock line remains available');
  }
});

test('an item only a recipe mentions is named by the recipe and is NOT in stock', () => {
  const index = buildIngredientIndex(
    payload([recipe('煮菜菜', [slot({ pantryItemId: 999, parsedName: 'Arugula', inStock: false })])]),
  );
  const item = byId(index, 999);
  assert.equal(item.name, 'Arugula');
  assert.equal(item.nameFrom, NAME_FROM_RECIPE);
  assert.equal(item.state, OUT_OF_STOCK);
  assert.deepEqual(item.otherNames, []);
  assert.deepEqual(item.stockLines, []);
});

test('a multi-candidate slot attaches the recipe ONLY to the stocked sibling', () => {
  const names = new Map([[208, '青葱'], [245, '大头葱']]);
  const scallion = slot({
    rawValue: '葱', parsedName: '葱', pantryItemId: 208, candidateItemIds: [208, 245],
    inStock: true,
  });
  for (const [stockedId, name] of names) {
    const index = buildIngredientIndex(
      payload([recipe('葱油面', [scallion])], {
        stockJoin: { lines: [{
          ...STOCK_LINES[0], text: name, core: name, pantryItemIds: [stockedId],
        }] },
      }),
    );
    assert.equal(index.counts.slots, 1, 'two item edges are still one recipe slot');
    assert.equal(index.counts.inStock, 1);
    assert.equal(index.counts.inStockWithoutRecipe, 0);
    const stocked = byId(index, stockedId);
    assert.deepEqual(stocked.recipes.map((entry) => entry.noteName), ['葱油面']);
    assert.equal(stocked.recipes[0].mainAvailability, 'all', 'any stocked candidate satisfies the slot');
    assert.equal(stocked.slotCount, 1);
    assert.equal(stocked.state, IN_STOCK);
    assert.equal(stocked.name, name);
    // The unstocked sibling is NOT a row at all. Before this rule, `葱` painted
    // two rows — one in stock and one out of stock — for one jar on the shelf.
    const unstockedId = [...names.keys()].find((id) => id !== stockedId);
    assert.equal(byId(index, unstockedId), undefined);
  }
});

test('a multi-candidate slot with NO stocked sibling is ONE out-of-stock row', () => {
  // The Kale shape without a Pantry.md line: four candidates, none held. Four
  // duplicate out-of-stock rows would be the same bug as four in-stock ghosts.
  const kale = slot({
    rawValue: 'Kale',
    parsedName: 'Kale',
    pantryItemId: 56,
    candidateItemIds: [10, 36, 56, 202],
    inStock: false,
  });
  const index = buildIngredientIndex(
    payload([recipe('微波菜菜', [kale])], { stockJoin: { lines: [] } }),
  );
  assert.equal(index.counts.slots, 1);
  assert.equal(index.items.length, 1);
  const row = byId(index, 56);
  assert.ok(row, 'the adopted id must be the one out-of-stock row');
  assert.equal(row.state, OUT_OF_STOCK);
  assert.deepEqual(row.recipes.map((entry) => entry.noteName), ['微波菜菜']);
  for (const id of [10, 36, 202]) assert.equal(byId(index, id), undefined, id);
});

test('Kale attaches to the stocked #202 and never emits a #56 “Kale · 在货” ghost', () => {
  // The v0.7.17 screenshot: candidateItemIds [10,36,56,202], only #202 is in
  // Pantry.md, and #56 (the adopted id) rendered as
  // `Kale — 取自菜谱（Pantry.md 没有对上的行）· 在货`. An unstocked sibling
  // must never carry the slot's `inStock: true`, and it must not be a row.
  const kale = slot({
    rawValue: 'Kale',
    parsedName: 'Kale',
    pantryItemId: 56,
    candidateItemIds: [10, 36, 56, 202],
    inStock: true,
  });
  const chopped = {
    lineIndex: 401,
    section: '1.2',
    text: '365 by Whole Foods Market, Organic Chopped Kale, 16 oz',
    core: 'Chopped Kale',
    stockJoinState: 'joined',
    tier: 2,
    pantryItemIds: [202],
    overrideKey: 'chopped kale',
    overrideName: null,
    repairHint: null,
  };
  const index = buildIngredientIndex(
    payload([recipe('微波菜菜', [kale])], {
      stockJoin: { lineCount: 1, unjoinedCount: 0, tierCounts: {}, guidance: '', lines: [chopped] },
    }),
  );
  const row = byId(index, 202);
  assert.ok(row, 'the stocked Chopped Kale row is missing');
  assert.equal(row.state, IN_STOCK);
  assert.equal(row.name, '365 by Whole Foods Market, Organic Chopped Kale');
  assert.equal(row.ids.length, 1);
  assert.deepEqual(row.recipes.map((entry) => entry.noteName), ['微波菜菜']);
  for (const id of [10, 36, 56]) {
    assert.equal(byId(index, id), undefined, `unstocked sibling #${id} became a row`);
  }
  const inStockNamedKale = index.items.filter(
    (item) => item.name === 'Kale' && item.state === IN_STOCK,
  );
  assert.deepEqual(inStockNamedKale, [], 'a recipe-only name claimed to be in stock');
});

test('absent or empty candidate lists fall back to the adopted id, not slot-level stock', () => {
  const index = buildIngredientIndex(payload([
    recipe('旧响应', [
      slot({ pantryItemId: 208 }),
      slot({ index: 1, pantryItemId: 245, candidateItemIds: [] }),
      slot({ index: 2, pantryItemId: null, candidateItemIds: [] }),
    ]),
  ], { stockJoin: { lines: [] } }));
  assert.equal(index.counts.slots, 2);
  assert.deepEqual(index.items.map((item) => [item.id, item.state]), [
    [208, OUT_OF_STOCK], [245, OUT_OF_STOCK],
  ]);
});

test('an item with no name from either source is labelled by its id, not invented', () => {
  const index = buildIngredientIndex(
    payload([recipe('无名', [slot({ pantryItemId: 7, parsedName: null, rawValue: '' })])]),
  );
  const item = byId(index, 7);
  assert.equal(item.name, 'Pantry Item #7');
  assert.equal(item.nameFrom, NAME_FROM_ID);
});

test('a stock line the join could not explain becomes a MISS, never a row', () => {
  const index = buildIngredientIndex(payload([]));
  // It is reported, so the view can print a pointer to 溯源…
  assert.equal(index.unresolvedLines.length, 1);
  assert.equal(index.unresolvedLines[0].text, 'Manukora Manuka Honey MGO 50+');
  assert.equal(index.unresolvedLines[0].overrideKey, 'manukora manuka honey mgo 50+');
  // …and it is NOT an item. A miss is a pantry line the join could not explain;
  // turning it into a Pantry Item would put a plausible-looking row on a screen
  // whose whole job is to be believed.
  assert.equal(byId(index, 999), undefined);
  for (const item of index.items) {
    assert.ok(!item.name.includes('Manukora'), 'a miss leaked into an item row');
    assert.ok(
      !item.stockLines.some((line) => line.lineIndex === 511),
      'the miss line was merged into an item',
    );
  }
});

test('a miss that somehow carries ids still does not set in-stock', () => {
  // Contradictory by construction — `_miss_line` always publishes an empty
  // `pantryItemIds` — and resolved towards "in stock" it would be the direction
  // that makes a wrong answer look right.
  const index = buildIngredientIndex(
    payload([], {
      stockJoin: {
        lineCount: 1,
        unjoinedCount: 1,
        tierCounts: {},
        guidance: '',
        lines: [
          {
            ...STOCK_LINES[2],
            pantryItemIds: [4242],
          },
        ],
      },
    }),
  );
  assert.equal(byId(index, 4242), undefined);
  assert.equal(index.unresolvedLines.length, 1);
});

test('the duplicate-name join (ids 90 + 116, ONE Pantry.md line) is ONE row, and keeps both ids', () => {
  const index = buildIngredientIndex(payload([]));
  const milk = index.items.filter((item) => item.stockLines.some((line) => line.lineIndex === 372));
  // Regression: two ids on one line used to paint the same name twice.
  assert.equal(milk.length, 1, 'one Pantry.md line must be exactly one row');
  assert.deepEqual(milk[0].ids, [90, 116], 'neither catalog id may be dropped');
  assert.equal(milk[0].id, 90, 'the row is keyed by the lowest id');
  assert.equal(milk[0].name, '365 By Whole Foods Market, Organic 1% Milk');
  assert.equal(milk[0].state, IN_STOCK);
  assert.equal(milk[0].stockLines.length, 1);
  const names = index.items.map((item) => item.name);
  assert.equal(new Set(names).size, names.length, 'no two rows may carry the same name here');
});

test('recipes that use EITHER duplicate id land on the one merged row, once each', () => {
  const index = buildIngredientIndex(
    payload([
      recipe('燕麦粥', [slot({ index: 0, pantryItemId: 90, inStock: true })]),
      recipe('奶茶', [
        slot({ index: 0, pantryItemId: 116, inStock: true }),
        slot({ index: 1, pantryItemId: 90, inStock: true }),
      ]),
    ]),
  );
  const milk = byId(index, 90);
  assert.equal(byId(index, 116), undefined, 'the higher id must not be a second row');
  assert.deepEqual(milk.recipes.map((entry) => entry.noteName), ['燕麦粥', '奶茶']);
  // 奶茶 names both ids: ONE recipe entry carrying both slots, not two links.
  assert.equal(milk.recipes[1].slots.length, 2);
  assert.equal(milk.slotCount, 3);
  assert.equal(index.counts.items, index.items.length);
});

test('a shared candidate slot is counted once on a merged stock row', () => {
  const index = buildIngredientIndex(payload([
    recipe('奶茶', [
      slot({ pantryItemId: 90, candidateItemIds: [90, 116] }),
      // 材料 and 调料 each number slots from 0: this is a second slot, not a duplicate.
      slot({ pantryItemId: 116, candidateItemIds: [116], isSeasoning: true }),
    ]),
  ]));
  const milk = byId(index, 90);
  assert.deepEqual(milk.ids, [90, 116]);
  assert.equal(index.counts.slots, 2);
  assert.equal(milk.slotCount, 2);
  assert.deepEqual(milk.recipes[0].slots.map((ref) => ref.isSeasoning), [false, true]);
});

test('a chain of shared lines (1+2, then 2+3) is one row, and unrelated ids stay apart', () => {
  const line = (lineIndex, ids) => ({
    lineIndex, section: '1', text: `line ${lineIndex}`, core: `core ${lineIndex}`,
    stockJoinState: 'joined', tier: 2, pantryItemIds: ids,
  });
  const index = buildIngredientIndex(
    payload([], {
      stockJoin: { lineCount: 3, unjoinedCount: 0, tierCounts: {}, guidance: '', lines: [line(1, [3, 2]), line(2, [1, 2]), line(3, [7])] },
    }),
  );
  assert.deepEqual(index.items.map((item) => item.ids), [[1, 2, 3], [7]]);
});

test('an in-stock item no recipe uses is KEPT and counted', () => {
  const index = buildIngredientIndex(payload([]));
  // 90 and 116 (one row) are on the shelf and in no recipe. This is the half of the
  // inventory a recipe-derived view can never produce, and it is the reason this
  // tab is not just the recipe list transposed.
  assert.equal(index.counts.inStock, 2); // 83, and 90+116 as ONE row
  assert.equal(index.counts.inStockWithoutRecipe, 2);
  assert.ok(byId(index, 90).recipes.length === 0);
});

test('nothing is filtered: an item you do NOT have is still a row', () => {
  const index = buildIngredientIndex(
    payload([recipe('煮菜菜', [slot({ pantryItemId: 999, inStock: false })])]),
  );
  // D4 makes a 0/6 recipe a first-class row; the same rule from the other side.
  // An item a recipe needs and the house lacks is the row someone opens this tab
  // to find, so there is no "in stock only" filter anywhere in this module — and
  // the two stock-only rows (83, and 90+116 merged) are here too, because the
  // fixture still has its Pantry.md lines.
  assert.equal(index.items.length, 3);
  assert.equal(byId(index, 999).state, OUT_OF_STOCK);
  assert.deepEqual(byId(index, 999).recipes.map((entry) => entry.noteName), ['煮菜菜']);
});

test('one Pantry Item in two slots of one recipe is ONE recipe entry, two slots', () => {
  const index = buildIngredientIndex(
    payload([
      recipe('炒菜', [
        slot({ index: 0, pantryItemId: 83 }),
        slot({ index: 1, pantryItemId: 83, parsedName: '空心菜' }),
      ]),
    ]),
  );
  const item = byId(index, 83);
  // F2 makes a recipe listing the same Pantry Item twice a conflict the user
  // resolves by editing the note, so it is not impossible on screen — and it
  // must not render as two recipes.
  assert.equal(item.recipes.length, 1);
  assert.equal(item.recipes[0].noteName, '炒菜');
  assert.deepEqual(item.recipes[0].slots.map((entry) => entry.index), [0, 1]);
  assert.equal(item.slotCount, 2);
});

test('the order is in-stock first, then code point, then id', () => {
  const index = buildIngredientIndex(
    payload([
      recipe('z', [
        slot({ pantryItemId: 500, parsedName: 'Zucchini', inStock: false }),
        slot({ index: 1, pantryItemId: 501, parsedName: 'apples', inStock: false }),
        slot({ index: 2, pantryItemId: 502, parsedName: 'Abalone', inStock: false }),
      ]),
    ]),
  );
  // 83 and 90+116 (one row) are in stock from the lines; the three recipe-only
  // items are not.
  // Inside the in-stock group the order is by NAME, and `365 By Whole Foods…`
  // (leading '3', code point 51) sorts before `空心菜嫩苗` — code-point order, not
  // a locale's, so the rendered order cannot depend on the device.
  assert.deepEqual(
    index.items.map((item) => item.id),
    [90, 83, 502, 500, 501],
  );
  // Code point, not locale: `localeCompare` would make the rendered order
  // depend on the device's locale, which is the reason `logic/sort.js` avoids it.
  // So 'A' (65) < 'Z' (90) < 'a' (97) — a locale would interleave the case
  // variants, and three rows whose names differ only in case would reorder
  // themselves when the phone's language changed.
  assert.deepEqual(index.items.slice(2).map((item) => item.name), ['Abalone', 'Zucchini', 'apples']);
});

test('seasoningOnly is a claim about slots, and is null when there are none', () => {
  const index = buildIngredientIndex(
    payload([
      recipe('料', [
        slot({ index: 0, pantryItemId: 1, isSeasoning: true, matchMethod: 'staples' }),
        slot({ index: 1, pantryItemId: 2, isSeasoning: false }),
        slot({ index: 2, pantryItemId: 2, isSeasoning: true }),
      ]),
    ]),
  );
  assert.equal(byId(index, 1).seasoningOnly, true, 'a 调料-only item must read as such');
  assert.equal(byId(index, 2).seasoningOnly, false, 'one 材料 格 is enough to clear it');
  // Known only to the Stock Join: no 格 at all, so "only 调料" is a claim about
  // slots the row does not have.
  assert.equal(byId(index, 83).seasoningOnly, null);
});

test('counts are the numbers the header line prints', () => {
  const index = buildIngredientIndex(
    payload([recipe('拌空心菜', [slot(), slot({ index: 1, pantryItemId: null })])]),
  );
  // The unresolved slot is not counted as a slot of any item — a slot with no
  // Pantry Item is a slot no ingredient row can be built from.
  assert.equal(index.counts.slots, 1);
  assert.equal(index.counts.items, 2); // 83, and 90+116 as one row
  assert.equal(index.counts.inStock, 2);
  assert.equal(index.counts.inStockWithoutRecipe, 1); // 90+116
  assert.equal(index.counts.stockLines, 3);
  assert.equal(index.counts.unresolvedLines, 1);
});

test('a malformed payload answers empty instead of throwing', () => {
  for (const bad of [undefined, null, {}, { recipes: null }, { recipes: [], stockJoin: 7 }]) {
    const index = buildIngredientIndex(bad);
    assert.deepEqual(index.items, []);
    assert.deepEqual(index.unresolvedLines, []);
    assert.equal(index.counts.items, 0);
  }
});

test('the function is pure: the payload it is given is not mutated', () => {
  const input = payload([recipe('拌空心菜', [slot()])]);
  const before = JSON.stringify(input);
  buildIngredientIndex(input);
  assert.equal(JSON.stringify(input), before);
});
