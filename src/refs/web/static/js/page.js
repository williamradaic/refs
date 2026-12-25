// What the main page (app.js) lends to the modules that change it: its state
// and the functions that draw it again. app.js fills this in when it starts, so
// a module can be loaded and tried without the rest of the page.

export const page = {
  state: { items: [], marked: new Map(), selected: 0 },
  loadSidebar: async () => {},
  markSidebar: () => {},
  search: () => {},
  renderDetail: () => {},
  undo: null,                   // undo the last move, rename or copy
  projectIcon: () => "",        // projects.js: the icon of a project or course, as html
};

// Go to a project or course, with the search emptied; or to a view ("settings").
export async function show({ collection = null, view = "all" }) {
  Object.assign(page.state, { collection, view, context: null, tag: null });
  await page.loadSidebar();
  page.markSidebar();
  page.search();
}

// The selected paper's row, to keep it selected when the list is drawn again.
export const selectedId = () => page.state.items[page.state.selected]?.id ?? null;

export const count = (n, one, many = `${one}s`) => `${Number(n).toLocaleString("en-US")} ${n === 1 ? one : many}`;
export const fileName = (path) => path?.split("/").pop() ?? "";
