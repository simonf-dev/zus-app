type Child = Node | string | number | null | undefined | false;
type Attrs = Record<string, string | number | boolean | EventListener | null | undefined>;

/** Malý pomocník pro tvorbu DOM bez frameworku. */
export function h<K extends keyof HTMLElementTagNameMap>(tag: K, attrs: Attrs = {}, ...children: Child[]): HTMLElementTagNameMap[K] {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v as EventListener);
    else if (k === "class") el.className = String(v);
    else if (v === true) el.setAttribute(k, "");
    else el.setAttribute(k, String(v));
  }
  for (const c of children) {
    if (c === null || c === undefined || c === false) continue;
    el.append(typeof c === "object" ? c : String(c));
  }
  return el;
}

export function formatDate(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleString("cs-CZ", { day: "numeric", month: "numeric", hour: "2-digit", minute: "2-digit" });
}

/** 1 nahrávka, 2 nahrávky, 5 nahrávek */
export function plural(n: number, one: string, few: string, many: string): string {
  return `${n} ${n === 1 ? one : n >= 2 && n <= 4 ? few : many}`;
}

export function formatDuration(s: number | null | undefined): string {
  if (s == null) return "";
  const m = Math.floor(s / 60);
  const r = Math.floor(s % 60);
  return `${m}:${String(r).padStart(2, "0")}`;
}

/** Přechod na jinou stránku appky bez načtení. */
export function go(path: string) {
  history.pushState(null, "", path);
  dispatchEvent(new PopStateEvent("popstate"));
  window.scrollTo(0, 0);
}

/** „hrát 5 dní v týdnu · tento týden 2 z 5“; počítají se dny s nahrávkou od pondělí. */
export function practiceText(perWeek: number | null, practiced: string[]): string {
  if (!perWeek) return "";
  const monday = new Date();
  monday.setHours(0, 0, 0, 0);
  monday.setDate(monday.getDate() - ((monday.getDay() + 6) % 7));
  const days = new Set(practiced.map((x) => new Date(x)).filter((d) => d >= monday).map((d) => d.toDateString())).size;
  return `${perWeekText(perWeek)} · tento týden ${days} z ${perWeek}`;
}

export const perWeekText = (n: number) => (n === 7 ? "hrát každý den" : `hrát ${plural(n, "den", "dny", "dní")} v týdnu`);

export async function copyText(text: string, btn: HTMLButtonElement) {
  try {
    await navigator.clipboard.writeText(text);
    const old = btn.textContent;
    btn.textContent = "Zkopírováno";
    setTimeout(() => (btn.textContent = old), 1500);
  } catch {
    window.prompt("Zkopírujte text:", text);
  }
}
