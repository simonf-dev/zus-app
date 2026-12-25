import { api } from "../api";
import { formatDate, formatDay, goalBar, h, plural, tempoText } from "../dom";
import type { PupilHome } from "../types";
import { badgesCard } from "./progress";

/** Domovská stránka žáka: poznámky z hodiny a úkoly do té příští. */
export async function pupilPage(root: HTMLElement) {
  const p = await api.home();
  document.title = `${p.name} – cvičení`;
  const active = p.assignments.filter((a) => !a.ended_at);
  const ended = p.assignments.filter((a) => a.ended_at);
  root.replaceChildren(
    h("h1", {}, p.name),
    p.lesson?.next_date ? h("p", { class: "lead" }, `Příští hodina ${formatDay(p.lesson.next_date)}`) : "",
    p.lesson?.note ? h("div", { class: "card" }, h("h2", {}, `Z hodiny ${formatDay(p.lesson.held_at)}`), h("p", { class: "note" }, p.lesson.note)) : "",
    h("h2", { class: "section" }, active.length ? "Úkoly do příští hodiny" : "Teď nemáš žádný úkol"),
    ...active.map(taskCard),
    badgesCard(p.badges),
    ended.length ? h("details", { class: "fold" }, h("summary", {}, `Dřívější úkoly (${ended.length})`), ...ended.map(taskCard)) : "",
  );
}

function taskCard(a: PupilHome["assignments"][number]) {
  const meta = a.n_submissions ? `${plural(a.n_submissions, "nahrávka", "nahrávky", "nahrávek")}, naposledy ${formatDate(a.last_submission_at!)}` : "ještě nenahráno";
  return h(
    "a",
    { class: "card task-link", href: `/zak/${encodeURIComponent(a.token)}`, "data-link": true },
    h("div", { class: "head" }, h("h2", {}, a.title), a.new_comments ? h("span", { class: "badge mid" }, "nový komentář") : null),
    a.ended_at ? null : goalBar(a),
    h("div", { class: "small muted facts" }, [tempoText(a.tempo_bpm), meta].filter(Boolean).join(" · ")),
  );
}
