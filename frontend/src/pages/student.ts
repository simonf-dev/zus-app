import { api, waitForResult } from "../api";
import { formatDate, formatDuration, h, store } from "../dom";
import { countIn, extFor, Recorder, TuningFork } from "../recorder";
import { plainScore, resultView } from "../result-view";
import { levelName } from "./rating";
import type { Assignment } from "../types";

interface MySub {
  id: string;
  created_at: string;
  duration_s?: number | null;
  summary?: string | null;
}

export async function studentPage(root: HTMLElement, token: string) {
  let a: Assignment;
  let xml: string;
  try {
    [a, xml] = await Promise.all([api.assignment("student", token), api.score("student", token)]);
  } catch (e) {
    root.replaceChildren(h("div", { class: "card error" }, (e as Error).message));
    return;
  }
  document.title = `${a.title} – cvičení`;
  // s osobním odkazem zná nahrávky server, starší společný odkaz si je pamatuje v prohlížeči
  const local = store<MySub[]>(`zus.student.${token}`, []);
  let subs: MySub[] = a.student ? a.submissions || [] : local.get();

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
    a.student ? h("a", { href: `/moje/${encodeURIComponent(a.student.home_token)}`, "data-link": true, class: "back" }, `← ${a.student.name}, moje úkoly`) : "",
    h("h1", {}, a.title),
    h("div", { class: "muted" }, `Tempo ${Math.round(a.tempo_bpm)} · přísnost: ${levelName(a.preset)}`),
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
    card.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function renderHistory() {
    const list = subs;
    history.replaceChildren(
      list.length
        ? h(
            "div",
            { class: "card" },
            h("h3", {}, "Moje nahrávky"),
            h("ul", { class: "plain" }, ...list.map((m) => h("li", {}, h("a", { href: "#", onclick: (e: Event) => (e.preventDefault(), void showResult(m.id)) }, formatDate(m.created_at)), h("span", { class: "small muted" }, [formatDuration(m.duration_s), m.summary].filter(Boolean).map((x) => ` · ${x}`).join(""))))),
          )
        : "",
    );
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
        subs = [{ id, created_at: new Date().toISOString() }, ...subs];
        if (!a.student) local.set(subs.slice(0, 30));
        renderHistory();
        status.textContent = "";
        await showResult(id);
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
