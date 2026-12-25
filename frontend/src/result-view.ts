import { OpenSheetMusicDisplay } from "opensheetmusicdisplay";
import type { Sheet } from "./api";
import { h } from "./dom";
import { MARKS, markSvg, renderScore, segmentPlayer, STATUS_COLORS, type ScoreHandle } from "./score-view.js";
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

const INFO = ["graze", "slide", "gap"];

function icon(kind: string, severity: string, played?: string | null) {
  const el = h("span", { class: "mark-icon" });
  el.innerHTML = markSvg(kind, severity, 18, kind === "wrong" && !played ? "a¹" : played);
  return el;
}

/** Klíče not s chybou, "takt:nota". */
const keyOf = (d: { measure_idx: number; note_index: number | null }) => `${d.measure_idx}:${d.note_index}`;
const mistakes = (r: AnalysisResult) => r.measures.flatMap((m) => m.details || []).filter((d) => d.note_index !== null);

export interface Compare {
  label: string;
  result: AnalysisResult;
}

/** Co se oproti vybrané dřívější nahrávce opravilo, co zůstalo a co je nové. Počítají se jen noty změřené v obou. */
function compare(now: AnalysisResult, before: AnalysisResult) {
  const measured = (r: AnalysisResult) => new Set(r.notes.filter((n) => n.kind === "note" && !["unplayed", "uncertain"].includes(n.status)).map(keyOf));
  const [a, b] = [measured(now), measured(before)];
  const cur = new Set(mistakes(now).map(keyOf));
  const old = new Set(mistakes(before).map(keyOf));
  const both = (k: string) => a.has(k) && b.has(k);
  return { fixed: [...old].filter((k) => !cur.has(k) && both(k)), stays: [...cur].filter((k) => old.has(k)), fresh: [...cur].filter((k) => !old.has(k) && both(k)) };
}

/** Rada na příští hraní místo popisu, co se stalo. */
const ADVICE: Record<string, string> = { high: "dej ji níž", low: "dej ji výš", early: "počkej na ni", late: "nastup dřív", wrong: "pozor na správný tón", missing: "nevynech ji", extra: "nic mezi noty nepřidávej", graze: "pozor na cizí tón", slide: "přejdi čistě, bez sjezdu", gap: "naváž bez mezery" };
const advice = (d: Detail) => `${d.text.replace(/\.$/, "")} → ${ADVICE[d.kind] ?? "pozor"}`;

/** Noty na další hraní se značkami z vybrané nahrávky. */
export async function practiceScore(frame: ScoreFrame, xml: string, result: AnalysisResult) {
  const all = [...result.measures.flatMap((m) => m.details || []), ...(result.clean || [])];
  const lines = (n: NoteResult) => all.filter((d) => keyOf(d) === keyOf(n)).map(advice);
  const pick = frame.el.querySelector<HTMLElement>(".pick");
  const hint = all.length ? "Barevně je jen to, co minule nesedělo. Ťukni na notu a uvidíš radu." : "Minule bylo všechno v pořádku.";
  if (pick) pick.textContent = hint;
  frame.handle = await renderScore(OpenSheetMusicDisplay, frame.box, xml, result, {
    practice: true,
    describe: lines,
    onSelect: (_m, n) => pick && (pick.textContent = (n && lines(n).join(" ")) || hint),
  });
  return { kinds: new Set(all.map((d) => d.kind)), count: new Set(mistakes(result).map(keyOf)).size };
}

export const practiceLegend = (kinds: Set<string>) =>
  h("div", { class: "legend" }, ...Object.keys(MARKS).filter((k) => kinds.has(k)).map((k) => h("span", {}, icon(k, INFO.includes(k) ? "info" : "error"), MARKS[k])));

function legend(kinds: Set<string>): HTMLElement {
  const colors: [string, string][] = [
    ["ok", "v pořádku"],
    ["warn", "drobnost"],
    ["error", "chyba"],
    ["extra", "nota navíc"],
    ["uncertain", "nešlo změřit"],
  ];
  return h(
    "div",
    { class: "legend" },
    ...colors.map(([k, label]) => h("span", {}, h("i", { style: `background:${STATUS_COLORS[k]}` }), label)),
    ...Object.keys(MARKS)
      .filter((k) => kinds.has(k))
      .map((k) => h("span", {}, icon(k, k === "fixed" ? "ok" : INFO.includes(k) ? "info" : "error"), MARKS[k])),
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
export async function resultView(root: HTMLElement, xml: string, result: AnalysisResult, audioUrl: string, before?: Compare | null): Promise<() => void> {
  root.innerHTML = "";
  const s = result.summary;
  const headline = h("div", { class: `summary ${s.measures_to_fix ? "bad" : s.measures_warn ? "mid" : "good"}` }, capitalize(s.text));
  const meta = h("div", { class: "muted small" }, result.tempo.text || "");
  const tips = s.tips?.length ? h("ul", { class: "tips" }, ...s.tips.map((t) => h("li", {}, t))) : null;
  const details = result.measures.flatMap((m) => m.details || []);
  const clean = result.clean || [];
  const diff = before && !result.mismatch ? compare(result, before.result) : null;
  const audio = h("audio", { controls: true, preload: "auto", src: audioUrl, class: "player" });
  const player = segmentPlayer(audio);
  const pick = h("div", { class: "pick", "aria-live": "polite" }, h("span", { class: "muted small" }, "Ťukni na notu (nebo na ni najeď myší) a uvidíš, co s ní bylo."));
  const frame = scoreFrame(pick);
  root.append(headline, meta, ...(diff ? [diffBox(diff, before!.label)] : []), ...(tips ? [tips] : []), legend(new Set([...details, ...clean].map((d) => d.kind).concat(diff?.fixed.length ? "fixed" : []))), frame.el, audio);

  let handle: ScoreHandle | null = null;
  const measureOf = new Map(result.measures.map((m) => [m.measure_idx, m]));
  const order = result.notes.filter((n) => n.kind === "note");

  const lines = (n: NoteResult, m: MeasureResult) => [...noteLines(n, m, clean), ...(diff?.fixed.includes(keyOf(n)) ? ["Oproti minule opraveno."] : [])];
  let current: NoteResult | null = null;
  const marked = new Set([...details, ...clean].filter((d) => d.note_index !== null).map(keyOf));
  const nextBad = (d: number) => {
    let i = current ? order.indexOf(current) : d > 0 ? -1 : order.length;
    do i += d;
    while (order[i] && !marked.has(keyOf(order[i])));
    return order[i];
  };
  const jumpBad = (d: number) => {
    const n = nextBad(d);
    if (n) show(measureOf.get(n.measure_idx)!, n);
  };
  // šipkami po chybách
  const onKey = (e: KeyboardEvent) => {
    if ((e.key !== "ArrowLeft" && e.key !== "ArrowRight") || e.altKey || e.ctrlKey || e.metaKey || (e.target as HTMLElement).matches("input, textarea, select, audio")) return;
    if (!frame.el.isConnected) return document.removeEventListener("keydown", onKey);
    e.preventDefault();
    jumpBad(e.key === "ArrowLeft" ? -1 : 1);
  };
  document.addEventListener("keydown", onKey);

  function show(m: MeasureResult, n: NoteResult | null) {
    handle?.select(m, n);
    current = n;
    const step = (d: number) => h("button", { type: "button", class: "small", disabled: !nextBad(d), onclick: () => jumpBad(d) }, d < 0 ? "‹ Chyba" : "Chyba ›");
    const text = n ? lines(n, m) : [m.issues.join(", ") || "V pořádku."];
    const playNote = () => n && n.onset_ms != null && player.play(Math.max(0, n.onset_ms - 400), (n.end_ms ?? n.onset_ms + 400) + 200);
    pick.replaceChildren(
      h("div", {}, ...text.map((t) => h("div", { class: "what" }, t)), h("div", { class: "small muted" }, n ? `Takt ${m.measure}, ${n.note_index + 1}. nota` : `Takt ${m.measure}`)),
      h("div", { class: "row center start" }, n && n.onset_ms != null ? h("button", { type: "button", class: "small", onclick: playNote }, "▶ Nota") : null, h("button", { type: "button", class: "small", onclick: () => player.play(m.start_ms, m.end_ms) }, "▶ Takt"), step(-1), step(1)),
    );
    playNote();
  }

  const jump = (d: Detail) => {
    const m = measureOf.get(d.measure_idx)!;
    show(m, order.find((n) => n.measure_idx === d.measure_idx && n.note_index === d.note_index) ?? null);
    player.play(d.start_ms, d.end_ms);
  };
  const row = (d: Detail) =>
    h("button", { type: "button", class: `detail st-${d.severity}`, onclick: () => jump(d) }, MARKS[d.kind] ? icon(d.kind, d.severity, d.played ?? "") : h("span", { class: "mark-icon" }), h("span", {}, d.note_index != null ? h("span", { class: "muted" }, `${d.note_index + 1}. nota: `) : null, d.text, diff?.stays.includes(keyOf(d)) ? h("span", { class: "badge again" }, "i minule") : null), h("span", { class: "play", "aria-label": "přehrát" }, "▶"));

  const bad = result.measures.filter((m) => m.status === "error" || m.status === "warn");
  if (bad.length) root.append(h("h3", {}, "Co opravit"), ...bad.map((m) => h("div", { class: `fix st-${m.status}` }, h("b", {}, `Takt ${m.measure}`), ...(m.details?.length ? m.details.map(row) : [h("div", { class: "small" }, m.issues.join(", "))]))));
  if (clean.length) root.append(h("h3", {}, "Čistota hry"), h("p", { class: "muted small" }, "Co se ozvalo mezi tóny. Do chyb se to nepočítá, může to být i dvojhmat nebo dozvuk."), ...clean.map((d) => h("div", { class: "fix" }, h("b", {}, `Takt ${d.measure}`), row(d))));

  frame.handle = handle = await renderScore(OpenSheetMusicDisplay, frame.box, xml, result, { onSelect: show, describe: lines, fixed: diff?.fixed });
  return () => {
    document.removeEventListener("keydown", onKey);
    frame.close();
    frame.handle?.destroy();
  };
}

function diffBox(d: ReturnType<typeof compare>, label: string) {
  const part = (cls: string, n: number, text: string) => h("span", { class: `badge ${cls}` }, `${text}: ${n}`);
  return h("div", { class: "diff" }, h("div", { class: "small muted" }, `Oproti nahrávce ${label}`), h("div", { class: "row" }, part("good", d.fixed.length, "opraveno"), part(d.stays.length ? "bad" : "", d.stays.length, "zůstává"), part(d.fresh.length ? "mid" : "", d.fresh.length, "nové")));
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
