import type { Goal } from "./types";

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

/** Cíl do příští hodiny a jeho plnění: text a proužek. */
export function goalBar(g: Goal): HTMLElement | null {
  if (!g.goal) return null;
  const left = g.goal - g.played;
  return h(
    "div",
    { class: `goal ${left <= 0 ? "done" : ""}` },
    h("div", {}, h("b", {}, `Zahráno ${g.played} z ${g.goal}`), left > 0 ? ` · zbývá ${left}×` : " · splněno"),
    h("div", { class: "bar" }, h("i", { style: `width:${Math.min(100, (100 * g.played) / g.goal)}%` })),
  );
}

/** „tempo 96“; 0 = neurčené (noty v PDF). */
export const tempoText = (bpm: number) => (bpm ? `tempo ${Math.round(bpm)}` : "");

/** Datum bez času; bere RRRR-MM-DD i celé ISO. */
export function formatDay(iso: string): string {
  const d = iso.length === 10 ? new Date(`${iso}T12:00`) : new Date(iso);
  return d.toLocaleDateString("cs-CZ", { weekday: "short", day: "numeric", month: "numeric" });
}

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

/** Tlačítko, které něco provede; s otázkou se nejdřív zeptá. */
export function action(label: string, run: () => Promise<void>, question?: string) {
  const b = h("button", { type: "button", class: question ? "danger small" : "small" }, label);
  b.addEventListener("click", async () => {
    if (question && !confirm(question)) return;
    b.disabled = true;
    try {
      await run();
    } catch (e) {
      b.disabled = false;
      alert((e as Error).message);
    }
  });
  return b;
}
