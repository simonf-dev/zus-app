import { OpenSheetMusicDisplay } from "opensheetmusicdisplay";
import type { Sheet } from "./api";
import { h } from "./dom";
import { MARKS, renderScore, segmentPlayer, STATUS_COLORS, type ScoreHandle } from "./score-view.js";
import type { AnalysisResult, Detail, MeasureResult, NoteResult } from "./types";

const ZOOMS = [0.8, 1, 1.25, 1.5];

export interface ScoreFrame {
  el: HTMLElement;
  box: HTMLElement;
  handle: Pick<ScoreHandle, "setZoom" | "destroy"> | null;
  close(): void;
}

/** Rámeček s notami, který jde roztáhnout přes celou obrazovku. `extra` zůstává vidět dole i tam. */
export function scoreFrame(extra?: HTMLElement, dock = false): ScoreFrame {
  const box = h("div", { class: "score" });
  let level = 1;
  let full = false;
  const button = (label: string, text: string, run: () => void) => h("button", { type: "button", class: "small", "aria-label": label, onclick: run }, text);
  const set = (on: boolean) => {
    full = on;
    el.classList.toggle("full", on);
    document.body.classList.toggle("score-full", on);
    document.body.classList.toggle("score-dock", on && dock);
    frame.handle?.setZoom(on ? ZOOMS[level] : null);
  };
  const zoom = (d: number) => {
    level = Math.max(0, Math.min(ZOOMS.length - 1, level + d));
    frame.handle?.setZoom(ZOOMS[level]);
  };
  const open = h("button", { type: "button", class: "small open", onclick: () => set(true) }, "Zvětšit noty");
  const bar = h("div", { class: "score-bar" }, open, button("Menší noty", "−", () => zoom(-1)), button("Větší noty", "+", () => zoom(1)), button("Zavřít velké noty", "Zavřít", () => set(false)));
  const el = h("div", { class: "score-frame" }, bar, box, extra);
  el.addEventListener("keydown", (e) => e.key === "Escape" && full && set(false));
  const frame: ScoreFrame = { el, box, handle: null, close: () => full && set(false) };
  return frame;
}

function legend(kinds: Set<string>): HTMLElement {
  const colors: [string, string][] = [
    ["ok", "v pořádku"],
    ["warn", "drobnost"],
    ["error", "chyba"],
    ["extra", "nota navíc"],
    ["uncertain", "nešlo změřit"],
  ];
  const symbols = new Map<string, string>();
  for (const [kind, [symbol, label]] of Object.entries(MARKS)) if (label && (kinds.has(kind) || (kind === "graze" && (kinds.has("slide") || kinds.has("gap"))))) symbols.set(symbol, label);
  return h(
    "div",
    { class: "legend" },
    ...colors.map(([k, label]) => h("span", {}, h("i", { style: `background:${STATUS_COLORS[k]}` }), label)),
    ...[...symbols].map(([symbol, label]) => h("span", {}, h("b", {}, symbol), ` ${label}`)),
  );
}

/** Jen noty bez výsledku (před nahráním). */
export async function plainScore(frame: ScoreFrame, sheet: Sheet) {
  if (typeof sheet !== "string") {
    const imgs = sheet.map((src, i) => h("img", { src, alt: `Noty, strana ${i + 1}`, class: "page" }));
    frame.box.replaceChildren(...imgs);
    return (frame.handle = { setZoom: (z) => imgs.forEach((img) => (img.style.width = z ? `${z * 100}%` : "")), destroy: () => frame.box.replaceChildren() });
  }
  return (frame.handle = await renderScore(OpenSheetMusicDisplay, frame.box, sheet, null));
}

/** Obarvené noty, detail vybrané noty a konkrétní seznam chyb s přehráním místa. */
export async function resultView(root: HTMLElement, xml: string, result: AnalysisResult, audioUrl: string): Promise<() => void> {
  root.innerHTML = "";
  const s = result.summary;
  const headline = h("div", { class: `summary ${s.measures_to_fix ? "bad" : s.measures_warn ? "mid" : "good"}` }, capitalize(s.text));
  const meta = h("div", { class: "muted small" }, result.tempo.text || "");
  const tips = s.tips?.length ? h("ul", { class: "tips" }, ...s.tips.map((t) => h("li", {}, t))) : null;
  const details = result.measures.flatMap((m) => m.details || []);
  const clean = result.clean || [];
  const audio = h("audio", { controls: true, preload: "auto", src: audioUrl, class: "player" });
  const player = segmentPlayer(audio);
  const pick = h("div", { class: "pick", "aria-live": "polite" }, h("span", { class: "muted small" }, "Ťukni na notu, ukáže se, co s ní bylo, a přehraje se."));
  const frame = scoreFrame(pick);
  root.append(headline, meta, ...(tips ? [tips] : []), legend(new Set([...details, ...clean].map((d) => d.kind))), frame.el, audio);

  let handle: ScoreHandle | null = null;
  const measureOf = new Map(result.measures.map((m) => [m.measure_idx, m]));
  const order = result.notes.filter((n) => n.kind === "note");

  function show(m: MeasureResult, n: NoteResult | null) {
    handle?.select(m, n);
    const i = n ? order.indexOf(n) : -1;
    const step = (d: number) => {
      const next = order[i + d];
      return h("button", { type: "button", class: "small", disabled: !next, "aria-label": d < 0 ? "Předchozí nota" : "Další nota", onclick: () => next && show(measureOf.get(next.measure_idx)!, next) }, d < 0 ? "‹" : "›");
    };
    const lines = n ? noteLines(n, m, clean) : [m.issues.join(", ") || "V pořádku."];
    const playNote = () => n && n.onset_ms != null && player.play(Math.max(0, n.onset_ms - 400), (n.end_ms ?? n.onset_ms + 400) + 200);
    pick.replaceChildren(
      h("div", {}, h("b", {}, n ? `Takt ${m.measure}, ${n.note_index + 1}. nota` : `Takt ${m.measure}`), ...lines.map((t) => h("div", {}, t))),
      h("div", { class: "row center start" }, n && n.onset_ms != null ? h("button", { type: "button", class: "small", onclick: playNote }, "▶ Nota") : null, h("button", { type: "button", class: "small", onclick: () => player.play(m.start_ms, m.end_ms) }, "▶ Takt"), n ? step(-1) : null, n ? step(1) : null),
    );
    playNote();
  }

  const jump = (d: Detail) => {
    const m = measureOf.get(d.measure_idx)!;
    show(m, order.find((n) => n.measure_idx === d.measure_idx && n.note_index === d.note_index) ?? null);
    player.play(d.start_ms, d.end_ms);
  };
  const row = (d: Detail) =>
    h("button", { type: "button", class: `detail st-${d.severity}`, onclick: () => jump(d) }, h("i", { "aria-hidden": "true" }, MARKS[d.kind]?.[0] ?? (d.kind === "extra" ? "+" : "•")), h("span", {}, d.note_index != null ? h("span", { class: "muted" }, `${d.note_index + 1}. nota: `) : null, d.text), h("span", { class: "play", "aria-label": "přehrát" }, "▶"));

  const bad = result.measures.filter((m) => m.status === "error" || m.status === "warn");
  if (bad.length) root.append(h("h3", {}, "Co opravit"), ...bad.map((m) => h("div", { class: `fix st-${m.status}` }, h("b", {}, `Takt ${m.measure}`), ...(m.details?.length ? m.details.map(row) : [h("div", { class: "small" }, m.issues.join(", "))]))));
  if (clean.length) root.append(h("h3", {}, "Čistota hry"), h("p", { class: "muted small" }, "Co se ozvalo mezi tóny. Do chyb se to nepočítá, může to být i dvojhmat nebo dozvuk."), ...clean.map((d) => h("div", { class: "fix" }, h("b", {}, `Takt ${d.measure}`), row(d))));

  frame.handle = handle = await renderScore(OpenSheetMusicDisplay, frame.box, xml, result, { onSelect: show });
  return () => {
    frame.close();
    frame.handle?.destroy();
  };
}

/** Nahrávka bez hodnocení (noty v PDF): jen poslech. */
export function audioView(root: HTMLElement, audioUrl: string) {
  root.replaceChildren(h("div", { class: "muted small" }, "Noty jsou v PDF, appka tuhle nahrávku nehodnotí."), h("audio", { controls: true, src: audioUrl, class: "player" }));
}

/** Co říct o jedné notě, i když je v pořádku nebo ji nešlo změřit. */
function noteLines(n: NoteResult, m: MeasureResult, clean: Detail[]): string[] {
  const mine = [...(m.details || []), ...clean].filter((d) => d.measure_idx === n.measure_idx && d.note_index === n.note_index).map((d) => d.text);
  if (mine.length) return mine;
  if (n.status === "unplayed") return ["Nezahráno."];
  if (n.status === "uncertain") return ["Nešlo spolehlivě změřit: šum, dvojzvuk nebo moc krátký tón. Nehodnotí se."];
  if (n.status !== "ok") return m.issues.length ? [m.issues.join(", ")] : ["Drobnost."];
  const c = n.cents == null ? 0 : Math.round(n.cents);
  return [`V pořádku${Math.abs(c) >= 5 ? `, o ${Math.abs(c)} centů ${c > 0 ? "výš" : "níž"}` : ""}.`];
}

function capitalize(s: string) {
  return s ? s[0].toUpperCase() + s.slice(1) : s;
}
