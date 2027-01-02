// Only link back to our own list. A pasted detail URL can contain arbitrary input.
export function leadsReturnPath(search: string): string {
  const destination = new URLSearchParams(search).get("returnTo");
  if (!destination || !/^\/leads(?:\?|$)/.test(destination)) return "/leads";
  const parsed = new URL(destination, "https://app.invalid");
  return parsed.pathname === "/leads" ? "/leads" + parsed.search : "/leads";
}

export function importDate(value?: string) {
  if (!value) return "";
  const date = new Date(value);
  return Number.isFinite(date.getTime()) ? date.toLocaleString(undefined, {
    month: "short", day: "numeric", year: "numeric", hour: "numeric", minute: "2-digit",
  }) : "";
}
