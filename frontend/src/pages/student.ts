import { api, waitForResult } from "../api";
import { CHECKS, checksState } from "../checks";
import { formatDate, formatDuration, goalBar, h, tempoText } from "../dom";
import { countIn, extFor, Metronome, Recorder, TuningFork } from "../recorder";
import { audioView, plainScore, practiceLegend, practiceScore, resultView, scoreFrame, type Compare, type FrameOptions } from "../result-view";
import { newBadges, progressCard } from "./progress";
import type { Assignment, SubmissionSummary } from "../types";

const comment = (text: string) => h("blockquote", { class: "comment" }, h("b", {}, "Učitel: "), text);

type Guide = Compare & { id: string };

// Hraje se přes celou obrazovku; kdo ji při hraní zavře, tomu už se sama neotevře.
let autoFull = true;

export async function studentPage(root: HTMLElement, token: string) {
  const a = await api.pupilTask(token);
  const sheet = await api.sheet("student", token, a.pages);
  document.title = `${a.title} – cvičení`;
  let subs = a.submissions;

  const goalBox = h("div", {}, a.ended_at ? null : goalBar(a));
  const scoreBox = h("div"); // čisté noty, nebo noty se značkami z vybrané nahrávky
  let score: ReturnType<typeof scoreFrame> | null = null;
  let shown = ""; // otevřený výsledek
  let compared: { id: string; with: Guide | null } | null = null; // s čím je srovnaný
  let guide: Guide | null = null; // podle které nahrávky se hraje
  const news = h("div");
  const progress = h("div");
  const status = h("div", { class: "rec-status", "aria-live": "polite" });
  const levelBar = h("div", { class: "level" }, h("i"));
  const recBtn = h("button", { type: "button", class: "primary big" }, "● Nahrát");
  const forkBtn = h("button", { type: "button" }, "Ladička A");
  const metroBtn = h("button", { type: "button", "aria-pressed": "false" }, h("i", { class: "beat" }), "Metronom");
  const cancelBtn = h("button", { type: "button", hidden: true }, "Zrušit");
  const resultBox = h("div", { class: "result" });
  const history = h("div", { class: "history" });

  let full = false; // jsou noty přes celou obrazovku?
  // co ukazovat: žákův filtr, výsledek u učitele zůstává podle jeho nastavení
  const wanted = CHECKS.map(([k]) => k).filter((k) => !(a.thresholds.skip || []).includes(k));
  let refresh = Promise.resolve();
  const checks = checksState(a.checks, wanted, (on) => {
    refresh = refresh.then(async () => {
      try {
        await api.rememberChecks(token, String(on) === String(wanted) ? [] : on);
        if (state !== "idle") return;
        if (shown) await showResult(shown, false, true);
        else if (guide) await playAgain(guide.id, true);
      } catch (e) {
        status.textContent = (e as Error).message;
      }
    });
  });
  const checksPanel = checks.view(); // jeden pro všechny rámečky, ať po přepočítání zůstane otevřený
  checksPanel.hidden = true;

  const frameOptions = (): FrameOptions => ({
    checks: a.pages ? undefined : checksPanel,
    title: a.title,
    dock: true,
    full,
    onFull: (on) => {
      full = on;
      if (state !== "idle") autoFull = on;
    },
  });

  // --- metronom -------------------------------------------------------------
  const metro = new Metronome();
  const beats = a.beats_per_measure || 4;
  let metroOn = false;
  let bpm = Math.round(a.tempo_bpm) || 80;
  const beat = (first: boolean) => {
    if (!metroBtn.isConnected) return metro.stop(); // odešlo se na jinou stránku
    const dot = metroBtn.querySelector(".beat")!;
    dot.classList.remove("hit", "first");
    void (dot as HTMLElement).offsetWidth; // znovu spustit bliknutí
    dot.classList.add("hit", ...(first ? ["first"] : []));
  };
  const bpmText = h("output", {}, bpm);
  const changeBpm = (d: number) => {
    bpm = Math.max(30, Math.min(240, bpm + d));
    bpmText.textContent = String(bpm);
    if (metro.playing && state === "idle") metro.start(bpm, beats, beat);
  };
  const stepper = h(
    "div",
    { class: "stepper", hidden: true },
    h("button", { type: "button", class: "small", "aria-label": "Pomaleji", onclick: () => changeBpm(-4) }, "−"),
    h("span", {}, "tempo ", bpmText),
    h("button", { type: "button", class: "small", "aria-label": "Rychleji", onclick: () => changeBpm(4) }, "+"),
    h("span", { class: "small muted" }, "Klepe i při nahrávání, nejlíp do sluchátek."),
  );
  metroBtn.addEventListener("click", () => {
    metroOn = !metroOn;
    metroBtn.setAttribute("aria-pressed", String(metroOn));
    stepper.hidden = !metroOn;
    if (!metroOn) metro.stop();
    else if (state === "idle") {
      stopFork();
      metro.start(bpm, beats, beat);
    }
  });

  const fork = new TuningFork();
  const stopFork = () => {
    fork.stop();
    forkBtn.textContent = "Ladička A";
  };
  forkBtn.addEventListener("click", () => {
    if (fork.playing) {
      stopFork();
    } else {
      metro.stop();
      fork.start();
      forkBtn.textContent = "■ Vypnout ladičku";
    }
  });

  const controls = h(
    "div",
    { class: "card controls" },
    h("div", { class: "row center" }, forkBtn, metroBtn, cancelBtn, recBtn),
    stepper,
      levelBar,
      status,
      h("div", { class: "small muted keys" }, "Mezerník: nahrát a hotovo"),
      h("div", { class: "small muted" }, a.pages ? "Nejdřív se nalaď. Stiskni „Nahrát“ a hraj, po dohrání stiskni „Hotovo“." : "Nejdřív se nalaď. Po stisku „Nahrát“ zazní jeden takt odpočtu, pak hraj. Po dohrání stiskni „Hotovo“."),
    );
  // noty přes celou obrazovku končí tam, kde začíná ovládání
  new ResizeObserver(() => document.body.style.setProperty("--dock", `${controls.offsetHeight}px`)).observe(controls, { box: "border-box" });

  root.replaceChildren(
    h("a", { href: "/", "data-link": true, class: "back" }, "← Moje úkoly"),
    h("h1", {}, a.title),
    h("div", { class: "muted facts" }, [tempoText(a.tempo_bpm), a.pages ? "bez hodnocení, poslechne si to učitel" : ""].filter(Boolean).join(" · ")),
    goalBox,
    fromTeacher(a, token),
    controls,
    a.pages ? "" : h("div", { class: "card" }, h("h2", {}, "Co kontrolovat"), h("p", { class: "small muted" }, "Přednastavil to učitel. Můžeš si to pro sebe přepnout, on uvidí výsledek podle svého nastavení."), checks.view(true)),
    news,
    resultBox,
    scoreBox,
    history,
    progress,
  );

  let cleanup: (() => void) | null = null;

  /** Připraví noty k hraní: čisté, nebo se značkami, na co si dát pozor podle vybrané nahrávky. */
  async function prepare(from: typeof guide) {
    guide = from;
    shown = "";
    cleanup?.();
    cleanup = null;
    score?.destroy();
    resultBox.replaceChildren();
    news.replaceChildren();
    score = scoreFrame({ ...frameOptions(), extra: from ? h("div", { class: "pick", "aria-live": "polite" }) : undefined });
    document.body.classList.toggle("practice", !!from);
    if (!from) {
      scoreBox.replaceChildren(score.el);
      await plainScore(score, sheet);
      return;
    }
    const info = h("div");
    const plain = h("button", { type: "button", class: "small", onclick: () => state === "idle" && void prepare(null) }, "Čisté noty");
    scoreBox.replaceChildren(h("div", { class: "card guide" }, h("div", { class: "head" }, h("h2", {}, "Na co si dát pozor"), plain), info, score.el));
    const { kinds, count } = await practiceScore(score, sheet as string, from.result, from.label);
    info.replaceChildren(h("p", {}, `Podle nahrávky ${from.label}: ${count ? `${count}× něco nesedělo.` : "bez chyb, jen tak dál."}`), practiceLegend(kinds));
    if (!full) scoreBox.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  async function playAgain(id: string, stay = false) {
    if (state !== "idle") return;
    if (autoFull && !stay) full = true;
    try {
      const s = await api.view(token, id, checks.value);
      if (s.result) await prepare({ id, label: formatDate(s.created_at), result: s.result });
    } catch (e) {
      status.textContent = (e as Error).message;
    }
  }

  /** S čím výsledek srovnat: s nahrávkou, podle které se hrálo, jinak s předchozí. */
  async function before(id: string, justPlayed: boolean): Promise<Guide | null> {
    if (justPlayed && guide) return guide;
    if (compared?.id === id && compared.with) {
      // jen se přepnuly kontroly: srovnávat pořád s tou samou, ale stejně zkontrolovanou
      const s = await api.view(token, compared.with.id, checks.value);
      return s.result ? { ...compared.with, result: s.result } : null;
    }
    const i = subs.findIndex((x) => x.id === id);
    const prev = subs.slice(i + 1).find((x) => x.status === "done" && !x.mismatch);
    if (i < 0 || !prev) return null;
    const s = await api.view(token, prev.id, checks.value).catch(() => null);
    return s?.result ? { id: prev.id, label: formatDate(s.created_at), result: s.result } : null;
  }

  async function showResult(id: string, justPlayed = false, recount = false) {
    if (!recount) resultBox.replaceChildren(h("div", { class: "card" }, h("div", { class: "spinner" }), a.pages ? " Ukládám nahrávku…" : " Vyhodnocuji nahrávku…"));
    let s = await waitForResult("student", token, id, (s) => {
      if (!recount && s.status === "queued" && s.queue_position) resultBox.querySelector(".card")!.lastChild!.textContent = ` Čekám ve frontě (${s.queue_position})…`;
    });
    if (s.status === "failed" || !s.result) {
      resultBox.replaceChildren(h("div", { class: "card error" }, s.error || "Analýza se nepovedla."));
      return;
    }
    if (typeof sheet === "string") s = await api.view(token, id, checks.value);
    if (!s.result) return;
    if (typeof sheet !== "string") {
      const card = h("div", { class: "card" });
      audioView(card, api.audioUrl("student", token, id));
      resultBox.replaceChildren(card);
      return;
    }
    const compareTo = s.result.mismatch ? null : await before(id, justPlayed);
    compared = { id, with: compareTo };
    cleanup?.();
    score?.destroy();
    score = null;
    scoreBox.replaceChildren();
    guide = null;
    shown = s.result.mismatch ? "" : id;
    document.body.classList.remove("practice");
    const card = h("div", { class: "card" });
    const again = s.result.mismatch ? null : h("button", { type: "button", class: "primary", onclick: () => void playAgain(id) }, "Hrát znovu podle téhle nahrávky");
    resultBox.replaceChildren(h("div", { class: "row center start" }, again, h("button", { type: "button", onclick: () => void prepare(null) }, "Čisté noty")), card);
    cleanup = await resultView(card, sheet, s.result, api.audioUrl("student", token, id), compareTo, frameOptions());
    const { status: state_, summary, duration_s } = s;
    subs = subs.map((x) => (x.id === id ? { ...x, status: state_, summary, duration_s } : x));
    renderHistory();
    if (!full && !recount) card.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  /** Vybere nahrávku jako nejlepší (na úkol je jen jedna), nebo výběr zruší. */
  function starButton(m: SubmissionSummary, after: () => void) {
    const b = h("button", { type: "button", class: `small ${m.starred ? "starred" : ""}`, "aria-pressed": m.starred ? "true" : "false" }, m.starred ? "★ Nejlepší" : "☆ Vybrat jako nejlepší");
    b.addEventListener("click", async () => {
      b.disabled = true;
      try {
        await api.star(token, m.id, !m.starred);
        const on = m.starred ? 0 : 1;
        subs = subs.map((x) => ({ ...x, starred: x.id === m.id ? on : 0 }));
        after();
      } catch (e) {
        b.disabled = false;
        alert((e as Error).message);
      }
    });
    return b;
  }

  function renderHistory() {
    progress.replaceChildren(progressCard(subs) ?? "");
    history.replaceChildren(
      subs.length
        ? h(
            "div",
            { class: "card" },
            h("h2", {}, "Moje nahrávky"),
            h("p", { class: "muted small" }, "Hvězdičkou označ tu nejlepší. Učitel uvidí, že si ji má poslechnout."),
            ...subs.map((m) =>
              h(
                "div",
                { class: "item wrap" },
                h(
                  "div",
                  {},
                  h("a", { href: "#", onclick: (e: Event) => (e.preventDefault(), void showResult(m.id)) }, formatDate(m.created_at)),
                  h("div", { class: "small muted" }, [formatDuration(m.duration_s), a.pages ? null : m.summary].filter(Boolean).join(" · ")),
                ),
                h(
                  "div",
                  { class: "row" },
                  a.pages || m.status !== "done" || m.mismatch ? null : h("button", { type: "button", class: "small", onclick: () => void playAgain(m.id) }, "Hrát znovu podle téhle"),
                  starButton(m, renderHistory),
                ),
                m.comment ? comment(m.comment) : null,
              ),
            ),
          )
        : "",
    );
    // komentáře jsou teď vidět, tak už nejsou nové
    for (const m of subs) {
      if (m.comment_seen !== 0) continue;
      m.comment_seen = 1;
      void api.commentSeen(token, m.id).catch(() => {});
    }
  }
  renderHistory();

  // --- nahrávání ------------------------------------------------------------
  const rec = new Recorder();
  let state: "idle" | "count" | "rec" | "upload" = "idle";
  let meterTimer = 0;
  let clockTimer = 0;
  let abort = new AbortController();

  // Mezerník nahrává a ukončuje; Enter na tlačítku ne, ten se snadno zmáčkne omylem.
  let tabbed = false; // ovládá se tabulátorem? (:focus-visible Chrome přepne už stiskem mezerníku)
  const onPointer = () => (tabbed = false);
  const onKey = (e: KeyboardEvent) => {
    if (!recBtn.isConnected) {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("pointerdown", onPointer);
      return;
    }
    if (e.key === "Tab") tabbed = true;
    const el = e.target as HTMLElement;
    if (e.key === "Enter" && el === recBtn) return e.preventDefault();
    if (e.code !== "Space" || e.ctrlKey || e.metaKey || e.altKey) return;
    // v polích a na tlačítku vybraném tabulátorem dělá mezerník to, co obvykle
    if (el.matches("input, textarea, select, audio") || (tabbed && el !== recBtn && el.matches("button, a, summary"))) return;
    e.preventDefault();
    if (!e.repeat && !recBtn.disabled) {
      el.blur();
      recBtn.click();
    }
  };
  document.addEventListener("keydown", onKey);
  document.addEventListener("pointerdown", onPointer);

  function meter() {
    (levelBar.firstChild as HTMLElement).style.width = `${Math.round(rec.level() * 100)}%`;
    meterTimer = requestAnimationFrame(meter);
  }

  function release() {
    metro.stop();
    clearInterval(clockTimer);
    cancelAnimationFrame(meterTimer);
    (levelBar.firstChild as HTMLElement).style.width = "0";
    recBtn.classList.remove("recording");
    cancelBtn.hidden = true;
    document.body.classList.remove("recording");
    forkBtn.hidden = false;
  }

  // zahodí rozehranou nahrávku, nic se neodešle ani nezapočítá
  cancelBtn.addEventListener("click", async () => {
    if (state !== "count" && state !== "rec") return;
    state = "idle";
    abort.abort();
    release();
    await rec.stop();
    rec.close();
    status.textContent = "Nahrávka je zahozená.";
    recBtn.disabled = false;
    recBtn.textContent = "● Nahrát";
  });

  recBtn.addEventListener("click", async () => {
    if (state === "idle") {
      // od otevřeného výsledku se hraje podle něj
      recBtn.disabled = true;
      if (!score) await (shown ? playAgain(shown) : prepare(null));
      if (!score) await prepare(null);
      recBtn.disabled = false;
      resultBox.querySelectorAll("audio").forEach((x) => x.pause());
      stopFork();
      metro.stop();
      if (autoFull) {
        full = true;
        score?.setFull(true);
      }
      try {
        await rec.open();
      } catch (e) {
        status.textContent = (e as Error).message;
        return;
      }
      meter();
      state = "count";
      recBtn.disabled = true;
      forkBtn.hidden = true;
      cancelBtn.hidden = false;
      document.body.classList.add("recording");
      abort = new AbortController();
      rec.start(); // nahrává už během odpočtu, ať se neusekne začátek
      // u PDF appka nezná takt ani tempo: odpočet jen s metronomem, kde tempo určil žák
      const tempo = metroOn ? bpm : a.tempo_bpm;
      const counted = metroOn || !a.pages;
      if (counted) {
        const next = await countIn(beats, tempo, (left) => (status.textContent = `${left}…`), abort.signal);
        if (next === null) return;
        if (metroOn) metro.start(bpm, beats, beat, next, 0.4);
      }
      state = "rec";
      recBtn.disabled = false;
      recBtn.textContent = "■ Hotovo";
      recBtn.classList.add("recording");
      const t0 = Date.now();
      status.textContent = "Nahrávám 0:00";
      clockTimer = window.setInterval(() => {
        const t = (Date.now() - t0) / 1000;
        status.textContent = `Nahrávám ${formatDuration(t)}`;
        if (counted && !a.pages) score?.follow(Math.floor((t * tempo) / 60 / beats));
      }, 500);
    } else if (state === "rec") {
      state = "upload";
      release();
      recBtn.disabled = true;
      const blob = await rec.stop();
      rec.close();
      try {
        status.textContent = "Odesílám…";
        const { id } = await api.upload(token, blob, "nahravka" + extFor(rec.mime), (f) => (status.textContent = `Odesílám ${Math.round(f * 100)} %`));
        subs = [{ id, created_at: new Date().toISOString(), status: "queued", error: null, summary: null, duration_s: null, comment: null, starred: 0 }, ...subs];
        renderHistory();
        status.textContent = a.pages ? "Ukládám…" : "Vyhodnocuji…";
        await showResult(id, true);
        status.textContent = "";
        const fresh = await api.pupilTask(token); // započítané zahrání
        goalBox.replaceChildren((!fresh.ended_at && goalBar(fresh)) || "");
        news.replaceChildren(newBadges(a.badges, fresh.badges) ?? "");
        a.badges = fresh.badges;
        subs = fresh.submissions;
        renderHistory();
      } catch (e) {
        status.textContent = (e as Error).message;
      } finally {
        state = "idle";
        recBtn.disabled = false;
        recBtn.textContent = "● Nahrát";
      }
    }
  });

  await prepare(null);
}

/** Vzkaz a ukázka od učitele. */
function fromTeacher(a: Assignment, token: string) {
  if (!a.note && !a.has_sample) return "";
  return h(
    "div",
    { class: "card" },
    h("h2", {}, "Od učitele"),
    a.note ? h("p", { class: "note" }, a.note) : null,
    a.has_sample ? h("div", { class: "small muted" }, "Ukázka, jak to má znít") : null,
    a.has_sample ? h("audio", { controls: true, preload: "metadata", src: api.sampleUrl("student", token), class: "player" }) : null,
  );
}
