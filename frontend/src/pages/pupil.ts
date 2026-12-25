import { api } from "../api";
import { formatDate, h, plural, practiceText } from "../dom";

/** Domovská stránka žáka: seznam jeho úkolů. */
export async function pupilPage(root: HTMLElement) {
  const p = await api.home();
  document.title = `${p.name} – cvičení`;
  root.replaceChildren(
    h("h1", {}, p.name),
    h("p", { class: "lead" }, p.assignments.length ? "Vyber si úkol a nahraj se." : "Zatím nemáš žádný úkol."),
    ...p.assignments.map((a) => {
      const plan = practiceText(a.per_week, a.practiced);
      return h(
        "a",
        { class: "card task-link", href: `/zak/${encodeURIComponent(a.token)}`, "data-link": true },
        h("div", { class: "head" }, h("h2", {}, a.title), a.new_comments ? h("span", { class: "badge mid" }, "nový komentář") : null),
        plan ? h("div", {}, plan[0].toUpperCase() + plan.slice(1)) : null,
        h(
          "div",
          { class: "small muted" },
          `Tempo ${Math.round(a.tempo_bpm)} · ${a.n_submissions ? `${plural(a.n_submissions, "nahrávka", "nahrávky", "nahrávek")}, naposledy ${formatDate(a.last_submission_at!)}` : "ještě nenahráno"}`,
        ),
      );
    }),
  );
}
