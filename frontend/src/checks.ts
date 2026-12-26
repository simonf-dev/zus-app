import { h } from "./dom";

/** Co se dá kontrolovat; pořadí a klíče jako CHECKS v backendu. */
export const CHECKS: [key: string, name: string, what: string][] = [
  ["notes", "Správné noty", "Jestli zazněl ten tón, který tam má být, a nic nechybí ani nepřebývá."],
  ["pitch", "Intonace", "Jestli je správný tón čistý, nebo moc vysoko či nízko."],
  ["rhythm", "Rytmus", "Jestli každá nota trvá správně dlouho a mezi tóny není mezera."],
  ["tempo", "Tempo", "Jestli je celkové tempo podle zadání a některý takt neujíždí."],
  ["clean", "Čistota", "Zavadění o jiný tón, sjezdy a mezery mezi tóny. Do chyb se nepočítá."],
];
export const ALL = CHECKS.map(([k]) => k);

export const checksText = (on: string[]) => (on.length === ALL.length ? "všechno" : CHECKS.filter(([k]) => on.includes(k)).map(([, l]) => l.toLowerCase()).join(", "));

export interface ChecksState {
  value: string[];
  /** nové ovládání napojené na stejný stav */
  view(help?: boolean): HTMLElement;
  set(on: string[]): void;
}

/** Přepínače, co ukazovat; `fallback` = jak to nastavil učitel. `onChange` přijde až po krátké pauze, ať jde přepnout víc věcí najednou. */
export function checksState(initial: string[], fallback: string[], onChange: (on: string[]) => void): ChecksState {
  const views = new Set<() => void>();
  let timer = 0;
  const state: ChecksState = {
    value: initial,
    set(on) {
      clearTimeout(timer);
      state.value = on;
      views.forEach((draw) => draw());
    },
    view(help = false) {
      const chips = h("div", { class: "chips checks-row", role: "group", "aria-label": "Co kontrolovat" });
      const reset = h("button", { type: "button", class: "text-button", onclick: () => toggle([...fallback]) }, "Jak to nastavil učitel");
      const draw = () => {
        reset.hidden = String(state.value) === String(fallback);
        chips.replaceChildren(
          ...CHECKS.map(([k, name, what]) => {
            const on = state.value.includes(k);
            return h("button", { type: "button", class: "chip check", "aria-pressed": on ? "true" : "false", title: what, onclick: () => toggle(on ? state.value.filter((x) => x !== k) : ALL.filter((x) => x === k || state.value.includes(x))) }, h("span", { "aria-hidden": "true" }, on ? "✓" : "–"), name);
          }),
          reset,
        );
      };
      views.add(draw);
      draw();
      return h("div", { class: "checks-view" }, chips, help ? h("details", {}, h("summary", {}, "Co která kontrola znamená"), h("ul", { class: "small" }, ...CHECKS.map(([, name, what]) => h("li", {}, h("b", {}, name), ` – ${what}`)))) : null);
    },
  };
  const toggle = (on: string[]) => {
    if (!on.length) return; // aspoň jedna věc zůstane
    state.set(on);
    timer = window.setTimeout(() => onChange(state.value), 600);
  };
  return state;
}
