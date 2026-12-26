// Small pieces of the sentences refs says.

export const count = (n, one, many = `${one}s`) => `${Number(n).toLocaleString("en-US")} ${n === 1 ? one : many}`;
export const fileName = (path) => path?.split("/").pop() ?? "";
export const short = (text, most = 60) => (text.length > most ? `${text.slice(0, most - 1)}…` : text);

// The first line of what the server said, as a sentence.
export function sentence(text) {
  const line = String(text ?? "").split("\n")[0].trim();
  return line ? line[0].toUpperCase() + line.slice(1) + (/[.!?…]$/.test(line) ? "" : ".") : "";
}

// A search without what a minus leaves out: -survey, -"field experiment", -author:smith.
export const wordsKept = (query) => query.replace(/(^|\s)[-−](?:["“”„][^"“”„]*["“”„]?|\S+)/g, "$1");
