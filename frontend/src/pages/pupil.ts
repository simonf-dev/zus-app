import { api } from "../api";
import { formatDate, h, plural } from "../dom";
import type { PupilHome } from "../types";

/** Osobní stránka žáka: seznam jeho úkolů. */
export async function pupilPage(root: HTMLElement, token: string) {
  let p: PupilHome;
  try {
    p = await api.pupil(token);
  } catch (e) {
    root.replaceChildren(h("div", { class: "card error" }, (e as Error).message));
    return;
  }
  document.title = `${p.name} – cvičení`;
  root.replaceChildren(
    h("h1", {}, p.name),
    h("p", { class: "lead" }, p.assignments.length ? "Vyber si úkol a nahraj se." : "Zatím nemáš žádný úkol."),
    ...p.assignments.map((a) =>
      h(
        "a",
        { class: "card task-link", href: `/zak/${encodeURIComponent(a.token)}`, "data-link": true },
        h("h2", {}, a.title),
        h(
          "div",
          { class: "small muted" },
          `Tempo ${Math.round(a.tempo_bpm)} · ${a.n_submissions ? `${plural(a.n_submissions, "nahrávka", "nahrávky", "nahrávek")}, naposledy ${formatDate(a.last_submission_at!)}` : "ještě nenahráno"}`,
        ),
      ),
    ),
  );
}
