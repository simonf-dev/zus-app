import { OpenSheetMusicDisplay } from "opensheetmusicdisplay";
import { ALL } from "./checks";
import type { Sheet } from "./api";
import { h } from "./dom";
import { MARKS, markSvg, renderScore, segmentPlayer, STATUS_COLORS, type ScoreHandle } from "./score-view.js";
import type { AnalysisResult, Detail, MeasureResult, NoteResult } from "./types";

type SheetHandle = Pick<ScoreHandle, "setZoom" | "fit" | "zoom" | "setCompact" | "destroy"> & Partial<Pick<ScoreHandle, "measureTop">>;

export interface FrameOptions {
  /** zůstává vidět pod notami i přes celou obrazovku */
  extra?: HTMLElement;
  title?: string;
  /** nechat dole místo pro ovládání nahrávání */
  dock?: boolean;
  full?: boolean;
  /** uživatel otevřel nebo zavřel celou obrazovku */
  onFull?: (on: boolean) => void;
  /** přepínače, co kontrolovat; přes celou obrazovku se schovají pod tlačítko */
  checks?: HTMLElement;
}

export interface ScoreFrame {
  el: HTMLElement;
  box: HTMLElement;
  attach(handle: SheetHandle): void;
  setFull(on: boolean): void;
  /** posune noty k taktu, který se má zrovna hrát */
  follow(measureIdx: number): void;
  destroy(): void;
}

const [MIN_ZOOM, MAX_ZOOM] = [0.3, 3.5];

/**
 * Rámeček s notami. Přes celou obrazovku se noty samy zmenší nebo zvětší, aby byly vidět všechny;
 * přibližuje se dvěma prsty, na touchpadu i tlačítky.
 */
export function scoreFrame(o: FrameOptions = {}): ScoreFrame {
  const box = h("div", { class: "sheet" });
  const scroller = h("div", { class: "score" }, box);
  let handle: SheetHandle | null = null;
  let full = false;
  let userZoom: number | null = null; // null = samo (v rámečku podle šířky, na celé obrazovce všechny noty)
  let touched = 0; // kdy uživatel naposledy posouval sám

  const apply = () => {
    if (!handle) return;
    handle.setCompact(full);
    if (full && userZoom === null) handle.fit(() => scroller.clientHeight - 2);
    else handle.setZoom(userZoom);
  };
  const zoomTo = (z: number | null, y = scroller.clientHeight / 2) => {
    const at = (scroller.scrollTop + y) / Math.max(1, scroller.scrollHeight);
    userZoom = z === null ? null : Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, z));
    apply();
    scroller.scrollTop = at * scroller.scrollHeight - y;
  };
  const setFull = (on: boolean) => {
    if (on === full) return;
    full = on;
    userZoom = null;
    el.classList.toggle("full", on);
    document.body.classList.toggle("score-full", on);
    document.body.classList.toggle("score-dock", on && !!o.dock);
    apply();
  };
  const byUser = (on: boolean) => {
    setFull(on);
    o.onFull?.(on);
  };
  const button = (label: string, text: string, run: () => void, cls = "") => h("button", { type: "button", class: `small ${cls}`, "aria-label": label, title: label, onclick: run }, text);
  const bar = h(
    "div",
    { class: "score-bar" },
    h("span", { class: "score-title" }, o.title),
    o.checks ? button("Co kontrolovat", "Kontrola", () => (o.checks!.hidden = !o.checks!.hidden)) : null,
    button("Noty přes celou obrazovku", "Celá obrazovka", () => byUser(true), "open"),
    button("Menší noty", "−", () => handle && zoomTo(handle.zoom() / 1.2)),
    button("Větší noty", "+", () => handle && zoomTo(handle.zoom() * 1.2)),
    button("Ukázat všechny noty najednou", "Vše", () => zoomTo(null)),
    button("Zavřít celou obrazovku", "Zavřít", () => byUser(false)),
  );
  const el = h("div", { class: "score-frame" }, bar, o.checks, scroller, o.extra);

  // --- přibližování dvěma prsty a touchpadem: hned se jen roztáhne obrázek, po dokončení se noty překreslí
  let live = 1;
  let timer = 0;
  const pinch = (factor: number, x: number, y: number) => {
    if (!handle) return;
    const z = handle.zoom();
    live = Math.max(MIN_ZOOM / z, Math.min(MAX_ZOOM / z, live * factor));
    const r = scroller.getBoundingClientRect();
    if (!box.style.transform) box.style.transformOrigin = `${x - r.left + scroller.scrollLeft}px ${y - r.top + scroller.scrollTop}px`;
    box.style.transform = `scale(${live})`;
    clearTimeout(timer);
    timer = window.setTimeout(() => {
      const next = z * live;
      live = 1;
      box.style.transform = "";
      zoomTo(next, y - r.top);
    }, 160);
  };
  scroller.addEventListener(
    "wheel",
    (e) => {
      touched = Date.now();
      if (!e.ctrlKey) return; // gesto na touchpadu chodí jako kolečko s Ctrl
      e.preventDefault();
      pinch(Math.exp(-Math.max(-20, Math.min(20, e.deltaY)) * 0.01), e.clientX, e.clientY);
    },
    { passive: false },
  );
  let spread = 0;
  const distance = (t: TouchList) => Math.hypot(t[0].clientX - t[1].clientX, t[0].clientY - t[1].clientY);
  scroller.addEventListener("touchstart", (e) => e.touches.length === 2 && (spread = distance(e.touches)), { passive: true });
  scroller.addEventListener(
    "touchmove",
    (e) => {
      touched = Date.now();
      if (e.touches.length !== 2 || !spread) return;
      e.preventDefault();
      const d = distance(e.touches);
      pinch(d / spread, (e.touches[0].clientX + e.touches[1].clientX) / 2, (e.touches[0].clientY + e.touches[1].clientY) / 2);
      spread = d;
    },
    { passive: false },
  );
  scroller.addEventListener("touchend", () => (spread = 0));

  // otočení mobilu, změna okna nebo výšky ovládání
  let size = "";
  let resize = 0;
  const watch = new ResizeObserver(() => {
    const now = `${scroller.clientWidth}x${scroller.clientHeight}`;
    if (!full || now === size) return;
    size = now;
    clearTimeout(resize);
    resize = window.setTimeout(() => full && apply(), 120);
  });
  watch.observe(scroller);
  const onEscape = (e: KeyboardEvent) => e.key === "Escape" && full && byUser(false);
  document.addEventListener("keydown", onEscape);

  const frame: ScoreFrame = {
    el,
    box,
    attach(next) {
      handle = next;
      if (full) apply();
    },
    setFull,
    follow(i) {
      if (!handle?.measureTop || scroller.scrollHeight <= scroller.clientHeight + 4 || Date.now() - touched < 8000) return;
      const y = handle.measureTop(i);
      if (y > scroller.scrollTop + 0.6 * scroller.clientHeight || y < scroller.scrollTop) scroller.scrollTo({ top: y - 0.15 * scroller.clientHeight, behavior: "smooth" });
    },
    destroy() {
      watch.disconnect();
      document.removeEventListener("keydown", onEscape);
      clearTimeout(timer);
      clearTimeout(resize);
      if (full) document.body.classList.remove("score-full", "score-dock");
      handle?.destroy();
      handle = null;
    },
  };
  if (o.full) setFull(true);
  return frame;
}

/** Stránky PDF: přes celou obrazovku vedle sebe tak, aby byly vidět všechny a co největší. */
function pagesHandle(box: HTMLElement, urls: string[]): SheetHandle {
  let width = 1; // podíl šířky
  let room: (() => number) | null = null;
  const imgs = urls.map((src, i) => h("img", { src, alt: `Noty, strana ${i + 1}`, class: "page", onload: () => layout() }));
  const layout = () => {
    if (room && imgs[0].naturalWidth) {
      const [W, H] = [box.clientWidth, room()];
      const ratio = Math.max(...imgs.map((x) => (x.naturalHeight || 1) / (x.naturalWidth || 1)));
      width = Math.max(...imgs.map((_, k) => Math.min(1 / (k + 1), H / Math.ceil(imgs.length / (k + 1)) / ratio / W)));
    }
    for (const img of imgs) img.style.width = `${width * 100}%`;
  };
  box.classList.add("pages");
  box.replaceChildren(...imgs);
  return {
    setZoom(z) {
      room = null;
      width = z ?? 1;
      layout();
    },
    fit(getHeight) {
      room = getHeight;
      layout();
    },
    zoom: () => width,
    setCompact() {},
    destroy: () => box.replaceChildren(),
  };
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
const ADVICE: Record<string, string> = { high: "dej ji níž", low: "dej ji výš", long: "drž ji kratší dobu", short: "drž ji déle", early: "nech pomlku doznít", late: "zkrať pomlku", wrong: "pozor na správný tón", missing: "nevynech ji", extra: "nic mezi noty nepřidávej", graze: "pozor na cizí tón", slide: "přejdi čistě, bez sjezdu", gap: "naváž bez mezery" };
const advice = (d: Detail) => `${d.text.replace(/\.$/, "")} → ${ADVICE[d.kind] ?? "pozor"}`;

/** Noty na další hraní se značkami z vybrané nahrávky. */
export async function practiceScore(frame: ScoreFrame, xml: string, result: AnalysisResult, label: string) {
  const all = [...result.measures.flatMap((m) => m.details || []), ...(result.clean || [])];
  const lines = (n: NoteResult) => all.filter((d) => keyOf(d) === keyOf(n)).map(advice);
  const pick = frame.el.querySelector<HTMLElement>(".pick");
  const hint = all.length ? `Značky z nahrávky ${label}. Ťukni na notu a uvidíš radu.` : `V nahrávce ${label} bylo všechno v pořádku.`;
  if (pick) pick.textContent = hint;
  const handle = await renderScore(OpenSheetMusicDisplay, frame.box, xml, result, {
    practice: true,
    describe: lines,
    onSelect: (_m, n) => pick && (pick.textContent = (n && lines(n).join(" ")) || hint),
  });
  frame.attach(handle);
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
  frame.attach(typeof sheet === "string" ? await renderScore(OpenSheetMusicDisplay, frame.box, sheet, null) : pagesHandle(frame.box, sheet));
}

/** Obarvené noty, detail vybrané noty a konkrétní seznam chyb s přehráním místa. */
export async function resultView(root: HTMLElement, xml: string, result: AnalysisResult, audioUrl: string, before?: Compare | null, frameOptions: FrameOptions = {}): Promise<() => void> {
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
  const pick = h(
    "div",
    { class: "pick", "aria-live": "polite" },
    h("div", { class: "only-full" }, h("b", {}, capitalize(s.text)), diff ? diffBadges(diff) : null),
    h("div", { class: "muted small" }, "Ťukni na notu (nebo na ni najeď myší) a uvidíš, co s ní bylo."),
  );
  const frame = scoreFrame({ ...frameOptions, extra: pick });
  root.append(headline, meta, ...(diff ? [diffBox(diff, before!.label)] : []), ...(tips ? [tips] : []), legend(new Set([...details, ...clean].map((d) => d.kind).concat(diff?.fixed.length ? "fixed" : []))), frame.el, audio);

  let handle: ScoreHandle | null = null;
  const measureOf = new Map(result.measures.map((m) => [m.measure_idx, m]));
  const order = result.notes.filter((n) => n.kind === "note");

  const lines = (n: NoteResult, m: MeasureResult) => [...noteLines(n, m, clean, result.checks), ...(diff?.fixed.includes(keyOf(n)) ? ["Oproti minule opraveno."] : [])];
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

  handle = await renderScore(OpenSheetMusicDisplay, frame.box, xml, result, { onSelect: show, describe: lines, fixed: diff?.fixed });
  frame.attach(handle);
  return () => {
    document.removeEventListener("keydown", onKey);
    frame.destroy();
  };
}

function diffBadges(d: ReturnType<typeof compare>) {
  const part = (cls: string, n: number, text: string) => h("span", { class: `badge ${cls}` }, `${text}: ${n}`);
  return h("div", { class: "row" }, part("good", d.fixed.length, "opraveno"), part(d.stays.length ? "bad" : "", d.stays.length, "zůstává"), part(d.fresh.length ? "mid" : "", d.fresh.length, "nové"));
}

const diffBox = (d: ReturnType<typeof compare>, label: string) => h("div", { class: "diff" }, h("div", { class: "small muted" }, `Oproti nahrávce ${label}`), diffBadges(d));

/** Nahrávka bez hodnocení (noty v PDF): jen poslech. */
export function audioView(root: HTMLElement, audioUrl: string) {
  root.replaceChildren(h("div", { class: "muted small" }, "Noty jsou v PDF, appka tuhle nahrávku nehodnotí."), h("audio", { controls: true, src: audioUrl, class: "player" }));
}

/** Co říct o jedné notě, i když je v pořádku nebo ji nešlo změřit. */
function noteLines(n: NoteResult, m: MeasureResult, clean: Detail[], checks?: string[]): string[] {
  const mine = [...(m.details || []), ...clean].filter((d) => d.measure_idx === n.measure_idx && d.note_index === n.note_index).map((d) => d.text);
  if (mine.length) return mine;
  if (n.status === "unplayed") return ["Nezahráno."];
  if (n.status === "uncertain" && !(checks ?? ALL).includes("notes")) return ["Tady zazněl jiný tón nebo ticho. Správné noty se teď nekontrolují."];
  if (n.status === "uncertain") return ["Nešlo spolehlivě změřit: šum, dvojzvuk nebo moc krátký tón. Nehodnotí se."];
  if (n.status !== "ok") return m.issues.length ? [m.issues.join(", ")] : ["Drobnost."];
  const c = n.cents == null || !(checks ?? ALL).includes("pitch") ? 0 : Math.round(n.cents);
  return [`V pořádku${Math.abs(c) >= 5 ? `, o ${Math.abs(c)} centů ${c > 0 ? "výš" : "níž"}` : ""}.`];
}

function capitalize(s: string) {
  return s ? s[0].toUpperCase() + s.slice(1) : s;
}
