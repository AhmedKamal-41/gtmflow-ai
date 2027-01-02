// Tab-local, session-scoped selection. Never persist company or contact data.
const KEY = "gtmflow:lead-selection";
export const MAX_SELECTED = 25;
export type Selection = Map<string, string>; // lead ID -> import ID

export function readSelection(scope: string): Selection {
  try {
    const stored = JSON.parse(sessionStorage.getItem(KEY) || "null");
    if (stored?.scope === scope && Array.isArray(stored.pairs)) {
      return new Map(stored.pairs.filter((pair: unknown) =>
        Array.isArray(pair) && pair.length === 2 && pair.every((id) => typeof id === "string"),
      ).slice(0, MAX_SELECTED));
    }
  } catch {
    // Storage may be blocked. The in-memory selection still works on this page.
  }
  return new Map();
}

export function clearSelection() {
  try { sessionStorage.removeItem(KEY); } catch { /* Storage is optional. */ }
}

export function saveSelection(scope: string, selected: Selection) {
  if (!selected.size) return clearSelection();
  try {
    sessionStorage.setItem(KEY, JSON.stringify({ scope, pairs: Array.from(selected) }));
  } catch { /* Storage is optional. */ }
}
