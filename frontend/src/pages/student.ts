import { api, waitForResult } from "../api";
import { formatDate, formatDuration, goalBar, h } from "../dom";
import { countIn, extFor, Recorder, TuningFork } from "../recorder";
import { plainScore, resultView } from "../result-view";
import { levelName } from "./rating";
import type { Assignment, SubmissionSummary } from "../types";

const comment = (text: string) => h("blockquote", { class: "comment" }, h("b", {}, "Učitel: "), text);

export async function studentPage(root: HTMLElement, token: string) {
  const [a, xml] = await Promise.all([api.pupilTask(token), api.score("student", token)]);
  document.title = `${a.title} – cvičení`;
  let subs = a.submissions;

  const goalBox = h("div", {}, a.ended_at ? null : goalBar(a));
  const scoreBox = h("div", { class: "score" });
  const status = h("div", { class: "rec-status", "aria-live": "polite" });
  const levelBar = h("div", { class: "level" }, h("i"));
  const recBtn = h("button", { type: "button", class: "primary big" }, "● Nahrát");
  const forkBtn = h("button", { type: "button" }, "Ladička A");
  const resultBox = h("div", { class: "result" });
  const history = h("div", { class: "history" });

  const fork = new TuningFork();
  forkBtn.addEventListener("click", () => {
    if (fork.playing) {
      fork.stop();
      forkBtn.textContent = "Ladička A";
    } else {
      fork.start();
      forkBtn.textContent = "■ Vypnout ladičku";
    }
  });

  root.replaceChildren(
    h("a", { href: "/", "data-link": true, class: "back" }, "← Moje úkoly"),
    h("h1", {}, a.title),
    h("div", { class: "muted" }, `Tempo ${Math.round(a.tempo_bpm)} · přísnost: ${levelName(a.preset)}`),
    goalBox,
    fromTeacher(a, token),
    h(
      "div",
      { class: "card controls" },
      h("div", { class: "row center" }, forkBtn, recBtn),
      levelBar,
      status,
      h("div", { class: "small muted" }, "Nejdřív se nalaď. Po stisku „Nahrát“ zazní jeden takt odpočtu, pak hraj. Po dohrání stiskni „Hotovo“."),
    ),
    resultBox,
    scoreBox,
    history,
  );

  let cleanup: (() => void) | null = null;
  const scoreHandle = await plainScore(scoreBox, xml);

  async function showResult(id: string) {
    resultBox.replaceChildren(h("div", { class: "card" }, h("div", { class: "spinner" }), " Vyhodnocuji nahrávku…"));
    const s = await waitForResult("student", token, id, (s) => {
      if (s.status === "queued" && s.queue_position) resultBox.querySelector(".card")!.lastChild!.textContent = ` Čekám ve frontě (${s.queue_position})…`;
    });
    if (s.status === "failed" || !s.result) {
      resultBox.replaceChildren(h("div", { class: "card error" }, s.error || "Analýza se nepovedla."));
      return;
    }
    cleanup?.();
    scoreHandle.destroy();
    scoreBox.remove();
    const card = h("div", { class: "card" });
    resultBox.replaceChildren(card);
    cleanup = await resultView(card, xml, s.result, api.audioUrl("student", token, id));
    subs = subs.map((x) => (x.id === id ? { ...x, status: s.status, summary: s.summary, duration_s: s.duration_s } : x));
    renderHistory();
    card.scrollIntoView({ behavior: "smooth", block: "start" });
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
                  h("div", { class: "small muted" }, [formatDuration(m.duration_s), m.summary].filter(Boolean).join(" · ")),
                ),
                starButton(m, renderHistory),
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

  function meter() {
    (levelBar.firstChild as HTMLElement).style.width = `${Math.round(rec.level() * 100)}%`;
    meterTimer = requestAnimationFrame(meter);
  }

  recBtn.addEventListener("click", async () => {
    if (state === "idle") {
      fork.stop();
      forkBtn.textContent = "Ladička A";
      try {
        await rec.open();
      } catch (e) {
        status.textContent = (e as Error).message;
        return;
      }
      meter();
      state = "count";
      recBtn.disabled = true;
      forkBtn.disabled = true;
      rec.start(); // nahrává už během odpočtu, ať se neusekne začátek
      await countIn(a.beats_per_measure || 4, a.tempo_bpm, (left) => (status.textContent = `${left}…`));
      state = "rec";
      recBtn.disabled = false;
      recBtn.textContent = "■ Hotovo";
      recBtn.classList.add("recording");
      const t0 = Date.now();
      status.textContent = "Nahrávám 0:00";
      clockTimer = window.setInterval(() => (status.textContent = `Nahrávám ${formatDuration((Date.now() - t0) / 1000)}`), 500);
    } else if (state === "rec") {
      state = "upload";
      clearInterval(clockTimer);
      cancelAnimationFrame(meterTimer);
      recBtn.classList.remove("recording");
      recBtn.disabled = true;
      const blob = await rec.stop();
      rec.close();
      try {
        status.textContent = "Odesílám…";
        const { id } = await api.upload(token, blob, "nahravka" + extFor(rec.mime), (f) => (status.textContent = `Odesílám ${Math.round(f * 100)} %`));
        subs = [{ id, created_at: new Date().toISOString(), status: "queued", error: null, summary: null, duration_s: null, comment: null, starred: 0 }, ...subs];
        renderHistory();
        status.textContent = "";
        await showResult(id);
        const fresh = await api.pupilTask(token); // započítané zahrání
        goalBox.replaceChildren((!fresh.ended_at && goalBar(fresh)) || "");
      } catch (e) {
        status.textContent = (e as Error).message;
      } finally {
        state = "idle";
        recBtn.disabled = false;
        forkBtn.disabled = false;
        recBtn.textContent = "● Nahrát znovu";
      }
    }
  });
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
