import { h } from "../dom";
import type { Assignment } from "../types";

export const LEVELS: Record<string, { name: string; note: string }> = {
  relaxed: { name: "Volná", note: "Hlásí hlavně špatné a vynechané tóny. Intonace v pořádku do ±40 centů, tempo do ±20 %." },
  beginner: { name: "Začátečník", note: "Přehlíží drobnosti. Intonace v pořádku do ±30 centů, tempo do ±10 %." },
  advanced: { name: "Pokročilý", note: "Intonace v pořádku do ±20 centů, tempo do ±10 %." },
  strict: { name: "Přísná", note: "Na soutěž nebo zkoušku. Intonace v pořádku do ±15 centů, tempo do ±5 %, hlásí každou drobnost." },
};
const CHECKS: [string, string][] = [
  ["pitch", "Intonace"],
  ["rhythm", "Rytmus"],
  ["tempo", "Tempo"],
];

export const levelName = (preset: string) => LEVELS[preset]?.name.toLowerCase() ?? preset;

/** Popis nastavení jednou větou, pro hlavičku úkolu. */
export function ratingText(a: Assignment): string {
  const skip = a.thresholds.skip || [];
  const parts = CHECKS.filter(([k]) => !skip.includes(k)).map(([, l]) => l.toLowerCase());
  return `Přísnost: ${levelName(a.preset)} · hodnotí se ${parts.join(", ")}`;
}

/** Pole formuláře pro přísnost: úroveň, co hodnotit, vlastní meze. */
export function ratingFields(a?: Assignment): HTMLElement[] {
  const th = a?.thresholds;
  const current = a?.preset ?? "beginner";
  const note = h("div", { class: "small muted level-note" }, LEVELS[current]?.note ?? "");
  const radios = Object.entries(LEVELS).map(([k, l]) => {
    const input = h("input", { type: "radio", name: "preset", value: k, checked: k === current });
    input.addEventListener("change", () => (note.textContent = l.note));
    return h("label", {}, input, l.name);
  });
  const num = (name: string, value: number | undefined, min: number, max: number) => h("input", { type: "number", name, min, max, step: 1, placeholder: "podle úrovně", value: th?.custom && value != null ? value : "" });
  return [
    h("fieldset", {}, h("legend", {}, "Přísnost"), h("div", { class: "checks" }, ...radios), note),
    h("fieldset", {}, h("legend", {}, "Co hodnotit"), h("div", { class: "checks" }, ...CHECKS.map(([k, l]) => h("label", {}, h("input", { type: "checkbox", "data-check": k, checked: !(th?.skip || []).includes(k) }), l)))),
    h(
      "details",
      {},
      h("summary", {}, "Vlastní meze intonace"),
      h("div", { class: "row" }, h("label", {}, "V pořádku do (centů)", num("cents_ok", th?.cents_ok, 5, 60)), h("label", {}, "Chyba nad (centů)", num("cents_err", th?.cents_err, 10, 100))),
    ),
  ];
}

/** Doporučení žákovi: jak často hrát a vzkaz. */
export function planFields(a?: Assignment): HTMLElement[] {
  const days = h("select", { name: "per_week" }, ...["Neurčeno", "1 den v týdnu", "2 dny v týdnu", "3 dny v týdnu", "4 dny v týdnu", "5 dní v týdnu", "6 dní v týdnu", "Každý den"].map((l, i) => h("option", { value: i, selected: i === (a?.per_week ?? 0) }, l)));
  return [
    h("label", {}, "Jak často hrát", days),
    h("label", {}, "Vzkaz k úkolu", h("textarea", { name: "note", rows: 3, maxlength: 1000, placeholder: "Na co si dát pozor, jak cvičit…" }, a?.note ?? "")),
  ];
}

export function ratingData(form: HTMLFormElement): FormData {
  const fd = new FormData(form);
  for (const k of ["tempo_bpm", "cents_ok", "cents_err", "library"]) if (!fd.get(k)) fd.delete(k);
  if (fd.get("library")) fd.delete("musicxml");
  form.querySelectorAll<HTMLInputElement>("[data-check]").forEach((c) => c.checked || fd.append("skip", c.dataset.check!));
  return fd;
}
