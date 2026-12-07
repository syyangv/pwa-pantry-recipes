/* The 食材 tab's index: group Ingredient slots by the Pantry Items that can
 * satisfy them, and Pantry.md lines by the Pantry Items they join.
 *
 * **PURE, AND IN `logic/` FOR THE REASON `sort.js` AND `chip-class.js` ARE.**
 * No DOM, no fetch, no storage, no clock. The grouping is the part with a
 * non-obvious answer, so it is separated from the view that paints it and can be
 * asserted on its own — `tests/js/logic/ingredient-index.test.mjs` drives this
 * module with the app's own frozen payload and the fake DOM is not involved at
 * all.
 *
 * **THE INPUT IS THE ONE `GET /api/recipes` RESPONSE, AND IT IS THE ONLY ONE.**
 * A second route serving the same Stock Join was the option weighed and
 * rejected, and `app/api/recipes.py`'s module docstring is where that argument
 * is made in full: this response already publishes two *derived* views of the
 * same `StockJoin` object (`stockUnjoinedCount` and every slot's
 * `stockJoinState`), so a second read of `Pantry.md` through a second TTL
 * window could contradict the number printed beside it in the first. A 食材 tab
 * that disagreed with the 菜谱 tab's chip colours on the same response would be
 * worse than no tab. So this is a PROJECTION of the response the recipe list
 * already reads, and it takes no input the list does not already have.
 *
 * **A ROW IS A PANTRY ITEM, NOT A RECIPE SLOT — WHICH IS WHY THE TWO SOURCES
 * HAVE TO BE MERGED.** `Pantry.md` is the user's own free text and a recipe's
 * `材料` is a list of names; the join between them is three tiers deep and can
 * miss (F1's weakest link). Grouping only the slots would produce an inventory
 * that omits everything in the house no recipe happens to mention — the
 * shopping-relevant half of the question — and grouping only the lines would
 * produce an inventory that cannot answer "what does this make?". So both are
 * read, and both are keyed by the id the join produced.
 *
 * **A ROW'S NAME COMES FROM `Pantry.md` WHEN THERE IS A STOCK LINE.** There is
 * no `canonical_name` in this payload. The tab uses the stock line without its
 * amounts or listing claims (`nameFrom: 'stock'`), or the parsed name when only
 * a recipe mentions it (`nameFrom: 'recipe'`). `otherNames` carries the other
 * source's names so a disagreement is *shown* rather than resolved silently —
 * `蒜` on a recipe and `蒜苗` on a pantry line is a real difference between two
 * files, and picking one would be the confident-wrong-answer class `AGENTS.md` #3
 * rules out.
 *
 * **PER-ITEM STOCK COMES ONLY FROM THE STOCK JOIN LINES.** A
 * Stock Join hit's `pantryItemIds` are all in `in_stock_ids` (that is what
 * `app/pantry/stock.py`'s `StockJoinHit` documents). A slot's `inStock` instead
 * means ANY candidate is held: it cannot mark each sibling item in stock.
 * A line whose `stockJoinState` is `unresolved` never sets the flag even if it
 * carries ids.
 *
 * **ONE PANTRY.MD LINE IS ONE ROW, EVEN WHEN THE JOIN HOLDS TWO CATALOG IDS.**
 * `app/pantry/stock.py` deliberately keeps BOTH catalog rows when two share a
 * normalized key (a re-ingested product: `organic 1% milk` is ids 90 and 116),
 * because "I have milk" cannot say which purchase record is meant — that is the
 * right answer for the stock set and for the 调试 provenance. It is the wrong
 * answer for a LIST of what is in the house: both ids carry the same line text,
 * so one row per id painted the same `365 By Whole Foods Market, Organic 1%
 * Milk` twice. Ids that one stock line names together are therefore merged into
 * one row (union-find, so a chain 1+2 / 2+3 is one row too). The row keeps every
 * id in `ids`, is keyed by the lowest, and unions the recipes of all of them —
 * nothing is dropped, and the payload and the join are untouched.
 *
 * **NOTHING IS FILTERED OUT, IN STOCK OR NOT.** D4's rule is that a `0/6` recipe
 * is a first-class row, and the same reasoning applies here from the other
 * side: an item a recipe needs and the house does not have is precisely the row
 * a user opens this tab to find. In-stock rows sort first; nothing is hidden,
 * collapsed, or thresholded. `counts.inStockWithoutRecipe` is what makes the
 * reverse case (in the house, in no recipe) countable rather than a surprise.
 *
 * **A SLOT'S `inStock` IS A FACT ABOUT THE SLOT, NOT ABOUT EACH CANDIDATE.**
 * `candidateItemIds` can name four Pantry Items (Kale: 10, 36, 56, 202) while
 * only one of them has a line in `Pantry.md`. A row per candidate therefore
 * painted an unstocked sibling with the slot's `inStock: true` — the v0.7.17
 * "Kale — 取自菜谱 · 在货" ghost on an id with no pantry line. So a slot is
 * attached only to the candidate ids that a resolved Stock Join line actually
 * holds; when **none** is held it is attached to the adopted id alone, one
 * out-of-stock row instead of four duplicate ones. An item only the Stock Join
 * knows still gets its own row, because that row comes from the line, not from
 * a slot.
 *
 * **RECIPE LINKS REPORT STOCK FOR THE WHOLE 材料 LIST.** They do not use the
 * server's `found`/`total` score, which can include Seasoning in strict mode
 * and can credit manual matches and assumed staples without Pantry Stock.
 *
 * **THE ORDER IS A TOTAL ORDER, DETERMINED WITHOUT A CLOCK OR A LOCALE.** In
 * stock first, then name by code point, then id ascending — the same
 * code-point rule `sort.js` uses and the same reason for it (`localeCompare`
 * would make the rendered order depend on the device's locale). `id` is the
 * final tiebreak so two Pantry Items sharing a display name cannot swap places
 * between renders.
 */

/** Where a row's display name came from. Shown, never resolved silently. */
export const NAME_FROM_STOCK = 'stock';
export const NAME_FROM_RECIPE = 'recipe';
export const NAME_FROM_ID = 'id';

/** In stock / not, as the two facts they are. Not a third state. */
export const IN_STOCK = 'in-stock';
export const OUT_OF_STOCK = 'out-of-stock';

// Pantry labels only: strip measured amounts at the edges, not digits in the
// middle of a product name (e.g. 365, 1% Milk, or MGO 50+). The Stock Join's
// `core` is a matching key, not a label: it also removes brands and punctuation.
const NUMBER = String.raw`(?:\d+\s+\d+/\d+|\d+(?:[.,/]\d+)?)`;
const UNIT = [
  String.raw`fl\.?\s*(?:oz|ounces?)|ounces?|oz|pounds?|lbs?|grams?|kilograms?|kg|mg|g`,
  'milliliters?|ml|liters?|l|pints?|quarts?|gallons?|pts?|qts?|gal',
  'tablespoons?|teaspoons?|tbsp|tsp|cups?|cloves?|packs?|counts?|servings?|ct',
  '千克|公斤|毫克|毫升|盎司|磅|升|两|斤|克|汤匙|茶匙|人份|个|枚|棵|瓣|片|把|勺',
  '罐|瓶|包|袋|盒|根|颗|条|头|支|份|只|粒|入',
].join('|');
const AMOUNT = String.raw`${NUMBER}(?:\s*[-–—~～]\s*${NUMBER})?(?:\s*[-‑])?\s*(?:${UNIT})\.?(?:\s*装)?(?:\s*[x×*]\s*\d+)?`;
const LEADING_AMOUNT = new RegExp(String.raw`^${AMOUNT}\s+`, 'i');
const TRAILING_AMOUNT = new RegExp(String.raw`[\s,，]*(?:[（(]\s*${AMOUNT}\s*[）)]|${AMOUNT})$`, 'i');
const PACKAGE_CLAUSE = new RegExp(String.raw`^${AMOUNT}\s+(?:bags?|bottles?|boxes|cans?|jars?|jugs?|pouches?)$`, 'i');

// Split retail clauses without splitting decimals, hyphenated words, or a
// parenthesized variety. Save the delimiters so unchanged names stay verbatim.
const LABEL_TOKEN = /[（(][^）)]*[）)]|【[^】]*】|\d,\d|(\s*[,，|｜]\s*|\s+[-–—]\s*|[-–—]\s+)/g;
const LISTING_CLAIM = new RegExp(`^(?:${[
  String.raw`\d+(?:[.,]\d+)?\s*(?:g|mg)\s+(?:protein|clear whey isolate)(?:\s+per serving)?`,
  String.raw`\d+\s+live active cultures`,
  'thai dessert inspired|refreshing flavor|post[- ]workout recovery',
  'made with real ingredients|grab and go coffee',
  String.raw`still bottled water with naturally occurring minerals(?:\s*&\s*electrolytes)?`,
  'pure crisp refreshing hydration',
].join('|')})$`, 'i');
const DETOX_CLAIM = /\s+(?:for\s+)?detox support(?=\s*(?:[（(]|$))/i;
const NUTRITION_BADGE = /\s*【(?:健康低卡|含膳食纤维)(?:\s+(?:健康低卡|含膳食纤维))*】/g;

function stripEdgeAmounts(value) {
  let label = value.trim().replace(LEADING_AMOUNT, '');
  // A multipack may list several amounts (e.g. `60g*5 300 克`).
  while (TRAILING_AMOUNT.test(label)) {
    label = label.replace(TRAILING_AMOUNT, '').trimEnd();
  }
  return label;
}

function itemLabel(value) {
  const source = String(value ?? '').trim();
  const parts = [];
  let start = 0;
  let separator = '';
  const keepClause = (end) => {
    const clause = source.slice(start, end).trim();
    // Only recognize standalone claims after a name: '25g Clear Whey Isolate'
    // can itself be the product when it comes first.
    if ((parts.length > 0 && LISTING_CLAIM.test(clause)) || PACKAGE_CLAUSE.test(clause)) return;
    const cleaned = stripEdgeAmounts(clause.replace(DETOX_CLAIM, '').replace(NUTRITION_BADGE, ''));
    if (cleaned) parts.push(parts.length ? separator + cleaned : cleaned);
  };
  for (const token of source.matchAll(LABEL_TOKEN)) {
    if (!token[1]) continue;
    keepClause(token.index);
    separator = token[1];
    start = token.index + token[0].length;
  }
  keepClause(source.length);
  // If the whole value resembles a claim, don't turn a real product into an id.
  return parts.join('') || stripEdgeAmounts(source);
}

function slotName(slot) {
  // rawValue is recipe source text, not an alternate item name.
  return itemLabel(slot?.parsedName);
}

function slotCandidateIds(slot) {
  const ids = slot && slot.candidateItemIds;
  if (Array.isArray(ids) && ids.length > 0) return ids;
  const id = slot && slot.pantryItemId;
  return id === null || id === undefined ? [] : [id];
}

function mainAvailability(slots) {
  let total = 0;
  let stocked = 0;
  for (const slot of slots) {
    if (!slot || slot.isSeasoning) continue;
    total += 1;
    // The server sets inStock when ANY candidate has Pantry Stock. Count once
    // per slot, including unresolved slots in the denominator.
    if (slot.inStock === true) stocked += 1;
  }
  if (total === 0) return 'not-applicable'; // No 材料 is not “all stocked”.
  if (stocked === total) return 'all';
  return stocked > 0 ? 'partial' : 'none';
}

function byCodePoint(a, b) {
  if (a < b) return -1;
  if (a > b) return 1;
  return 0;
}

function touch(byId, id) {
  let item = byId.get(id);
  if (item) return item;
  item = {
    id,
    name: null,
    nameFrom: null,
    otherNames: [],
    state: OUT_OF_STOCK,
    stockLines: [],
    /* `noteName -> entry`, NOT a concatenated string key. A `\`${id} ${noteName}\``
     * key looks fine and is a collision waiting to happen (id 1 + "2 3" and id
     * 12 + "3" are the same string), and the separator I first reached for was a
     * literal NUL byte — which works and makes the file BINARY to git, so it
     * becomes invisible to grep and to every diff. Two levels of Map have no
     * separator to get wrong. */
    byRecipe: new Map(),
    /* `null` until a slot says otherwise: an item only the Stock Join knows has
     * no 格 at all, and "only 调料" is a claim about slots it does not have. */
    seasoningOnly: null,
    recipeNames: [],
  };
  byId.set(id, item);
  return item;
}

/** A slot's contribution to one row: which recipe, which 格, and which kind. */
function slotRef(recipe, slot) {
  return {
    noteName: recipe.noteName,
    index: slot.index,
    isSeasoning: Boolean(slot.isSeasoning),
    matchMethod: slot.matchMethod,
    // This is stock for the whole slot, not for the Pantry Item holding this ref.
    inStock: Boolean(slot.inStock),
  };
}

/**
 * Fold the Pantry Items one resolved stock line names together into one. Returns
 * a new array of items; the inputs are not mutated beyond what `touch` built.
 */
function mergeCoClaimedItems(byId, lines) {
  const parent = new Map();
  const find = (id) => {
    let root = id;
    while (parent.has(root) && parent.get(root) !== root) root = parent.get(root);
    return root;
  };
  for (const line of lines) {
    if ((line && line.stockJoinState) === 'unresolved') continue;
    const ids = (Array.isArray(line && line.pantryItemIds) ? line.pantryItemIds : []).filter(
      (id) => byId.has(id),
    );
    for (const id of ids) if (!parent.has(id)) parent.set(id, id);
    for (let i = 1; i < ids.length; i += 1) {
      const a = find(ids[0]);
      const b = find(ids[i]);
      // The lowest id is the root, so the row key never depends on line order.
      if (a !== b) parent.set(Math.max(a, b), Math.min(a, b));
    }
  }
  const groups = new Map();
  for (const [id, item] of byId) {
    const root = find(id);
    if (!groups.has(root)) groups.set(root, []);
    groups.get(root).push(item);
  }
  return [...groups.entries()].map(([root, members]) => {
    const sorted = [...members].sort((a, b) => a.id - b.id);
    const first = sorted[0];
    if (sorted.length === 1) return { ...first, ids: [first.id] };
    const stockLines = [];
    const seenLines = new Set();
    const byRecipe = new Map();
    const recipeNames = [];
    let seasoningOnly = null;
    for (const member of sorted) {
      for (const line of member.stockLines) {
        if (seenLines.has(line.lineIndex)) continue;
        seenLines.add(line.lineIndex);
        stockLines.push(line);
      }
      for (const [noteName, entry] of member.byRecipe) {
        const existing = byRecipe.get(noteName);
        if (existing) existing.slots.push(...entry.slots);
        else byRecipe.set(noteName, { ...entry, slots: [...entry.slots] });
      }
      for (const name of member.recipeNames) if (!recipeNames.includes(name)) recipeNames.push(name);
      if (member.seasoningOnly !== null) {
        seasoningOnly = seasoningOnly === null ? member.seasoningOnly : seasoningOnly && member.seasoningOnly;
      }
    }
    // One slot may contribute the same reference through several co-claimed ids.
    for (const entry of byRecipe.values()) entry.slots = [...new Set(entry.slots)];
    return {
      id: root,
      ids: sorted.map((member) => member.id),
      name: null,
      nameFrom: null,
      otherNames: [],
      state: sorted.some((member) => member.state === IN_STOCK) ? IN_STOCK : OUT_OF_STOCK,
      stockLines,
      byRecipe,
      seasoningOnly,
      recipeNames,
    };
  });
}

/**
 * The whole index. `payload` is a `GET /api/recipes` body; a missing or
 * malformed one yields empty collections and zeroed counts rather than throwing,
 * because the caller renders an empty state and a thrown TypeError would take
 * the tab down instead of answering "there is nothing here".
 */
export function buildIngredientIndex(payload) {
  const body = payload && typeof payload === 'object' ? payload : {};
  const recipes = Array.isArray(body.recipes) ? body.recipes : [];
  const join = body.stockJoin && typeof body.stockJoin === 'object' ? body.stockJoin : {};
  const lines = Array.isArray(join.lines) ? join.lines : [];

  const byId = new Map();
  /* `item.byRecipe` keeps ONE entry per (item, recipe), so a recipe that uses the
   * same Pantry Item in two 格 is ONE row with two slot references rather than
   * two rows. F2 makes a recipe listing the same Pantry Item twice a conflict the
   * user resolves by editing the note, so it is not impossible on screen and must
   * not be rendered as two recipes. */
  const unresolvedLines = [];
  let slotCount = 0;

  /* Which catalog ids a real, resolved Pantry.md line actually holds. A slot's
   * `inStock` is "any candidate is held"; it cannot say *which* candidate, and a
   * row built from that flag would claim the unstocked sibling is in stock. So a
   * multi-candidate slot is attached only to the siblings this set contains. */
  const stockedIds = new Set();
  for (const line of lines) {
    if ((line && line.stockJoinState) === 'unresolved') continue;
    const ids = Array.isArray(line && line.pantryItemIds) ? line.pantryItemIds : [];
    for (const id of ids) if (id !== null && id !== undefined) stockedIds.add(id);
  }

  for (const recipe of recipes) {
    const slots = Array.isArray(recipe && recipe.ingredients) ? recipe.ingredients : [];
    const availability = mainAvailability(slots);
    for (const slot of slots) {
      const ids = slotCandidateIds(slot);
      if (!ids.length) continue;
      slotCount += 1;
      const name = slotName(slot);
      const ref = slotRef(recipe, slot);
      /* ONE row per slot when nothing is held. Before this, a Kale slot with
       * four candidates painted four identical out-of-stock rows. */
      const stocked = ids.filter((id) => stockedIds.has(id));
      const adopted = slot && slot.pantryItemId;
      const targets = stocked.length
        ? stocked
        : [adopted === null || adopted === undefined ? ids[0] : adopted];
      for (const id of targets) {
        const item = touch(byId, id);
        if (name && !item.recipeNames.includes(name)) item.recipeNames.push(name);
        item.seasoningOnly =
          item.seasoningOnly === null ? ref.isSeasoning : item.seasoningOnly && ref.isSeasoning;
        // Insertion order, so the recipes on a row follow the response's own recipe
        // order: deterministic for a given payload, with no sort of its own that
        // could disagree with the list tab about the same recipe.
        let entry = item.byRecipe.get(recipe.noteName);
        if (!entry) {
          entry = {
            noteName: recipe.noteName,
            found: recipe.found,
            total: recipe.total,
            mainAvailability: availability,
            slots: [],
          };
          item.byRecipe.set(recipe.noteName, entry);
        }
        entry.slots.push(ref);
      }
    }
  }

  for (const line of lines) {
    const ids = Array.isArray(line && line.pantryItemIds) ? line.pantryItemIds : [];
    const unresolved = (line && line.stockJoinState) === 'unresolved';
    if (unresolved) {
      // Kept, and never merged into an item. A miss is a pantry line the join
      // could not explain; it is not a Pantry Item, and inventing one for it
      // would put a plausible-looking row on a screen whose whole job is to be
      // believed. The view prints a pointer to 溯源 instead of a fake row.
      unresolvedLines.push({
        lineIndex: line.lineIndex,
        section: line.section,
        text: line.text,
        core: line.core,
        overrideKey: line.overrideKey,
        overrideName: line.overrideName,
      });
      continue;
    }
    for (const id of ids) {
      if (id === null || id === undefined) continue;
      const item = touch(byId, id);
      // A hit's ids are all in `in_stock_ids` — see the header note.
      item.state = IN_STOCK;
      item.stockLines.push({
        lineIndex: line.lineIndex,
        section: line.section,
        text: line.text,
        core: line.core,
        state: line.stockJoinState,
        tier: line.tier,
      });
    }
  }

  const merged = mergeCoClaimedItems(byId, lines);

  const items = merged.map((item) => {
    // The stock line the user wrote, earliest line first — the note's own order
    // is the order they are looking for a line in.
    const linesByPosition = [...item.stockLines].sort(
      (a, b) => Number(a.lineIndex) - Number(b.lineIndex),
    );
    const stockName = itemLabel(linesByPosition[0]?.text);
    const recipeName = item.recipeNames.length ? item.recipeNames[0] : '';
    let name = stockName || recipeName;
    let nameFrom = stockName ? NAME_FROM_STOCK : NAME_FROM_RECIPE;
    if (!name) {
      // No name from either source. The id is a real fact and the least
      // misleading label available — it is not a name, and it is not a claim to
      // have found one.
      name = `Pantry Item #${item.id}`;
      nameFrom = NAME_FROM_ID;
    }
    const otherNames = nameFrom === NAME_FROM_STOCK
      ? item.recipeNames.filter((candidate) => candidate !== stockName)
      : [];
    const recipes = [...item.byRecipe.values()];
    // `slotCount` is ALSO the outer count of slots that resolved to an item, so
    // this one is named for what it counts rather than shadowing it.
    const itemSlots = recipes.reduce((total, entry) => total + entry.slots.length, 0);
    return {
      id: item.id,
      ids: item.ids,
      name,
      nameFrom,
      otherNames,
      state: item.state,
      seasoningOnly: item.seasoningOnly,
      slotCount: itemSlots,
      stockLines: linesByPosition,
      recipes,
    };
  });

  items.sort((a, b) => {
    if (a.state !== b.state) return a.state === IN_STOCK ? -1 : 1;
    const byName = byCodePoint(a.name, b.name);
    if (byName !== 0) return byName;
    return a.id - b.id;
  });

  return {
    items,
    unresolvedLines,
    counts: {
      items: items.length,
      inStock: items.filter((item) => item.state === IN_STOCK).length,
      inStockWithoutRecipe: items.filter(
        (item) => item.state === IN_STOCK && item.recipes.length === 0,
      ).length,
      slots: slotCount,
      stockLines: lines.length,
      unresolvedLines: unresolvedLines.length,
    },
  };
}
