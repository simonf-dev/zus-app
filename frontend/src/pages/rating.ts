import { CHECKS, checksText } from "../checks";
import { h } from "../dom";
import type { Assignment } from "../types";

const LEVELS: [key: string, name: string][] = [
  ["beginner", "Začátečník"],
  ["advanced", "Pokročilý"],
  ["strict", "Přísná"],
];
/** Kontroly, u kterých jde zvolit přísnost, a co která úroveň znamená (viz PRESETS v backendu). */
const MEANING: Record<string, string[]> = {
  pitch: ["do 30 centů", "do 20 centů", "do 15 centů"],
  rhythm: ["do ¼ doby", "do 0,18 doby", "do 0,12 doby"],
  tempo: ["do 10 %", "do 10 %, hlídá takty", "do 5 %"],
};

type Rated = Pick<Assignment, "preset" | "thresholds">;
const levelOf = (a: Rated, k: string) => a.thresholds.levels?.[k] ?? a.preset;
const levelName = (key: string) => (LEVELS.find(([k]) => k === key)?.[1] ?? key).toLowerCase();
const active = (a: Rated) => CHECKS.map(([k]) => k).filter((k) => !(a.thresholds.skip || []).includes(k));

/** Přísnost krátce: jedna úroveň, nebo výčet, když se liší. */
export function levelText(a: Rated): string {
  const rated = active(a).filter((k) => MEANING[k]);
  const levels = new Set(rated.map((k) => levelOf(a, k)));
  if (!rated.length) return checksText(active(a));
  if (levels.size === 1) return levelName([...levels][0]);
  return rated.map((k) => `${checksText([k])} ${levelName(levelOf(a, k))}`).join(", ");
}

/** Popis nastavení jednou větou, pro hlavičku úkolu. */
export const ratingText = (a: Rated) => `Kontroluje se: ${checksText(active(a))} · přísnost: ${levelText(a)}`;

/** Co kontrolovat a jak přísně, každá věc zvlášť. */
export function ratingFields(a?: Assignment): HTMLElement[] {
  const skip = a?.thresholds.skip || [];
  const selects = CHECKS.map(([k, , what]) => {
    const now = skip.includes(k) ? "off" : MEANING[k] ? (a ? levelOf(a, k) : "beginner") : "on";
    const options = MEANING[k] ? LEVELS.map(([key, name], i) => [key, `${name} (${MEANING[k][i]})`]) : [["on", "Kontrolovat"]];
    return h("select", { "data-check": k, title: what }, ...[...options, ["off", "Nekontrolovat"]].map(([v, l]) => h("option", { value: v, selected: v === now }, l)));
  });
  const all = LEVELS.map(([key, name]) =>
    h("button", { type: "button", class: "small", onclick: () => selects.forEach((s) => s.value !== "off" && MEANING[s.dataset.check!] && (s.value = key)) }, name),
  );
  const th = a?.thresholds;
  const num = (name: string, value: number | undefined, min: number, max: number) => h("input", { type: "number", name, min, max, step: 1, placeholder: "podle úrovně", value: th?.custom && value != null ? value : "" });
  return [
    h(
      "fieldset",
      {},
      h("legend", {}, "Co kontrolovat a jak přísně"),
      h("div", { class: "row center start all-levels" }, h("span", { class: "small muted" }, "Všechno najednou:"), ...all),
      ...CHECKS.map(([, name, what], i) => h("label", { class: "check-row" }, h("span", {}, name, h("span", { class: "small muted" }, what)), selects[i])),
      h("div", { class: "small muted level-note" }, "Žák si to může pro sebe přepnout. Vy uvidíte výsledky vždycky podle tohohle nastavení."),
    ),
    h(
      "details",
      {},
      h("summary", {}, "Vlastní meze intonace"),
      h("div", { class: "row" }, h("label", {}, "V pořádku do (centů)", num("cents_ok", th?.cents_ok, 5, 60)), h("label", {}, "Chyba nad (centů)", num("cents_err", th?.cents_err, 10, 100))),
    ),
  ];
}

/** Zadání pro žáka: kolikrát hrát, vzkaz a tempo. */
export function planFields(a?: Assignment): HTMLElement[] {
  return [
    h("label", {}, "Kolikrát zahrát do příští hodiny", h("input", { type: "number", name: "goal", min: 0, max: 50, step: 1, inputmode: "numeric", placeholder: "neurčeno", value: a ? (a.goal ?? "") : 5 })),
    h("label", {}, "Vzkaz k úkolu", h("textarea", { name: "note", rows: 3, maxlength: 1000, placeholder: "Na co si dát pozor, jak cvičit…" }, a?.note ?? "")),
    h("label", {}, "Tempo (dob za minutu)", h("input", { type: "number", name: "tempo_bpm", min: 20, max: 300, step: "any", inputmode: "decimal", placeholder: "podle not", value: a?.tempo_bpm || "" })),
  ];
}

export function ratingData(form: HTMLFormElement): FormData {
  const fd = new FormData(form);
  for (const k of ["tempo_bpm", "cents_ok", "cents_err", "goal"]) if (!fd.get(k)) fd.delete(k);
  const levels: string[] = [];
  form.querySelectorAll<HTMLSelectElement>("select[data-check]").forEach((s) => {
    const k = s.dataset.check!;
    if (s.value === "off") fd.append("skip", k);
    else if (MEANING[k]) {
      fd.set(`level_${k}`, s.value);
      levels.push(s.value);
    }
  });
  // celková úroveň (kolik drobností už dělá oranžový takt) je ta nejmírnější ze zvolených
  fd.set("preset", LEVELS.map(([k]) => k).find((k) => levels.includes(k)) ?? "beginner");
  return fd;
}
