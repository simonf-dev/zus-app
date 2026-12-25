import { api } from "../api";
import { action, formatDay, go, goalBar, h } from "../dom";
import type { Lesson, Review, StudentDetail } from "../types";

type Task = StudentDetail["assignments"][number];

/** Zápis hodiny: poznámky, co z úkolů platí dál a co končí, cíle do příští hodiny. */
export async function lessonPage(root: HTMLElement, studentId: string): Promise<void> {
  const d = await api.student(studentId);
  const name = d.student.name;
  document.title = `Hodina – ${name}`;
  const f = noteFields();
  const tasks = d.assignments.filter((a) => !a.ended_at).map(taskReview);
  const err = h("div", { class: "error", role: "alert" });
  const submit = h("button", { type: "submit", class: "primary" }, "Uložit hodinu");
  const form = h(
    "form",
    {},
    h("div", { class: "card" }, h("h2", {}, "Úkoly od minula"), ...(tasks.length ? tasks.map((t) => t.el) : [h("p", { class: "muted" }, "Žák teď nemá žádný úkol.")])),
    h("div", { class: "card" }, h("h2", {}, "Poznámky"), f.el),
    h("p", { class: "muted small" }, "Po uložení se zahrání začnou počítat od nuly. Nový úkol přidáte hned v dalším kroku."),
    err,
    h("div", { class: "row" }, submit, h("a", { href: `/admin/zak/${studentId}`, "data-link": true, class: "button" }, "Zrušit")),
  );
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    submit.disabled = true;
    try {
      await api.createLesson(studentId, { ...f.value(), tasks: tasks.map((t) => t.value()) });
      go(`/admin/zak/${studentId}?novy`);
    } catch (ex) {
      err.textContent = (ex as Error).message;
      submit.disabled = false;
    }
  });
  root.replaceChildren(h("a", { href: `/admin/zak/${studentId}`, "data-link": true, class: "back" }, `← ${name}`), h("h1", {}, "Zápis hodiny"), h("p", { class: "lead" }, `${name} · ${formatDay(new Date().toISOString())}`), form);
}

function noteFields(l?: Lesson) {
  const week = new Date();
  week.setDate(week.getDate() + 7);
  const iso = `${week.getFullYear()}-${String(week.getMonth() + 1).padStart(2, "0")}-${String(week.getDate()).padStart(2, "0")}`;
  const note = h("textarea", { rows: 4, maxlength: 5000, placeholder: "Co jsme dělali, co se povedlo, na co se zaměřit…" }, l?.note ?? "");
  const secret = h("textarea", { rows: 2, maxlength: 5000 }, l?.private_note ?? "");
  const next = h("input", { type: "date", value: l ? (l.next_date ?? "") : iso });
  return {
    el: h("div", {}, h("label", {}, "Z hodiny (uvidí i žák)", note), h("label", {}, "Jen pro mě", secret), h("label", {}, "Příští hodina", next)),
    value: () => ({ note: note.value, private_note: secret.value, next_date: next.value || null }),
  };
}

function taskReview(a: Task) {
  const goal = h("input", { type: "number", min: 0, max: 50, inputmode: "numeric", placeholder: "neurčeno", value: a.goal ?? "" });
  const note = h("textarea", { rows: 2, maxlength: 1000 }, a.note ?? "");
  const next = h("div", {}, h("label", {}, "Kolikrát zahrát do příští hodiny", goal), h("label", {}, "Vzkaz k úkolu", note));
  const radio = (label: string, keep: boolean) => {
    const input = h("input", { type: "radio", name: `keep-${a.teacher_token}`, checked: keep });
    input.addEventListener("change", () => (next.hidden = !keep));
    return { input, el: h("label", {}, input, label) };
  };
  const yes = radio("Platí dál", true);
  const no = radio("Končí", false);
  return {
    el: h("div", { class: "review" }, h("h3", {}, a.title), goalBar(a) ?? h("div", { class: "small muted" }, `Zahráno ${a.played}×`), h("div", { class: "checks" }, yes.el, no.el), next),
    value: () => ({ token: a.teacher_token, keep: yes.input.checked, goal: Number(goal.value) || 0, note: note.value }),
  };
}

/** Karta „Průběh“: zapsané hodiny od nejnovější. */
export function lessonsCard(lessons: Lesson[], reload: () => Promise<void>) {
  return h("div", { class: "card" }, h("h2", {}, "Průběh hodin"), ...(lessons.length ? lessons.map((l) => lessonItem(l, reload)) : [h("p", { class: "muted" }, "Zatím žádná zapsaná hodina.")]));
}

export const reviewText = (r: Review) => `zahráno ${r.played}${r.goal ? ` z ${r.goal}` : "×"} · ${r.keep ? `platí dál${r.next_goal ? `, ${r.next_goal}×` : ""}` : "končí"}`;

function lessonItem(l: Lesson, reload: () => Promise<void>) {
  const f = noteFields(l);
  const form = h("form", {}, f.el, h("div", { class: "row" }, h("button", { type: "submit", class: "small" }, "Uložit"), action("Smazat zápis", () => api.deleteLesson(l.id).then(reload), "Smazat zápis hodiny? Zahrání se pak počítají zase od předchozí hodiny. Úkoly zůstanou, jak jsou.")));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api.editLesson(l.id, f.value());
      await reload();
    } catch (ex) {
      alert((ex as Error).message);
    }
  });
  return h(
    "div",
    { class: "lesson" },
    h("b", {}, formatDay(l.held_at)),
    l.note ? h("p", { class: "note" }, l.note) : null,
    l.private_note ? h("p", { class: "note private" }, h("span", { class: "badge" }, "jen pro mě"), " ", l.private_note) : null,
    ...l.review.map((r) => h("div", { class: "small" }, h("b", {}, r.title), ` · ${reviewText(r)}`)),
    h("details", { class: "edit" }, h("summary", {}, "Upravit"), form),
  );
}
