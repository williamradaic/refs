// Keeping what is on the screen as the text of a search. Run by tests/test_page.py.
import test from "node:test";
import assert from "node:assert/strict";

const js = new URL("../../src/refs/web/static/js/", import.meta.url);
const { withFilters } = await import(new URL("words.js", js));

test("what is open goes after what was typed", () => {
  assert.equal(withFilters(" market  power ", []), "market power");
  assert.equal(withFilters("market", ["#bets", "read:unread"]), "market #bets read:unread");
});

test("an open quote is closed, so that it does not take the filters in", () => {
  assert.equal(withFilters('"market power', ["#bets"]), '"market power" #bets');
  assert.equal(withFilters('-"market power" x', ["#bets"]), '-"market power" x #bets');
});
