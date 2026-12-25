import { api } from "../api";
import { copyText, h } from "../dom";
import type { Assignment, Student } from "../types";
import { loadAsAdmin } from "./login";
import { ratingData, ratingFields } from "./rating";

export async function createPage(root: HTMLElement): Promise<void> {
  document.title = "Nový úkol – Cvičení ZUŠ";
  const o = await loadAsAdmin(root, api.overview, () => void createPage(root));
  if (o) render(root, o.students);
}

function render(root: HTMLElement, students: Student[]) {
  const err = h("div", { class: "error", role: "alert" });
  const file = h("input", { type: "file", name: "musicxml", accept: ".musicxml,.xml,.mxl,application/vnd.recordare.musicxml+xml", required: true });
  const submit = h("button", { type: "submit", class: "primary" }, "Vytvořit úkol");

  const form = h(
    "form",
    { class: "card" },
    h("label", {}, "Název úkolu", h("input", { name: "title", required: true, maxlength: 200, placeholder: "Wohlfahrt op. 45 č. 1, tempo 80" })),
    h("label", {}, "Noty (MusicXML: .musicxml, .xml nebo .mxl)", file),
    h("label", {}, "Tempo (dob za minutu)", h("input", { type: "number", name: "tempo_bpm", min: 20, max: 300, step: 1, placeholder: "z not, jinak 80" })),
    ...ratingFields(),
    h(
      "fieldset",
      {},
      h("legend", {}, "Komu úkol zadat"),
      students.length
        ? h("div", { class: "checks" }, ...[...students].sort((a, b) => a.name.localeCompare(b.name, "cs")).map((s) => h("label", {}, h("input", { type: "checkbox", name: "students", value: s.id }), s.name)))
        : h("p", { class: "muted small" }, "Zatím nemáte žádné žáky. Přidáte je v ", h("a", { href: "/admin", "data-link": true }, "Přehledu"), ", úkol jim zadáte i později."),
    ),
    err,
    submit,
  );

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    err.textContent = "";
    submit.disabled = true;
    submit.textContent = "Nahrávám noty…";
    const fd = ratingData(form);
    try {
      showCreated(root, await api.createAssignment(fd));
    } catch (ex) {
      err.textContent = (ex as Error).message;
    } finally {
      submit.disabled = false;
      submit.textContent = "Vytvořit úkol";
    }
  });

  root.replaceChildren(h("h1", {}, "Nový úkol"), h("p", { class: "lead" }, "Nahrajte noty a vyberte žáky. Žák se na mobilu nahraje a appka ukáže, které takty má procvičit."), form);
}

export function studentLinks(students: Assignment["students"]) {
  return (students || []).map((s) => {
    const btn = h("button", { type: "button", class: "small" }, "Kopírovat odkaz");
    btn.addEventListener("click", () => copyText(s.url, btn));
    return h("div", { class: "item" }, h("div", {}, h("b", {}, s.name)), btn);
  });
}

function showCreated(root: HTMLElement, a: Assignment) {
  root.replaceChildren(
    h("h1", {}, "Úkol je připravený"),
    h("p", { class: "lead" }, a.title),
    h(
      "div",
      { class: "card" },
      h("h2", {}, "Zadáno žákům"),
      ...(a.students?.length ? studentLinks(a.students) : [h("p", { class: "muted" }, "Zatím nikomu. Zadáte ho na stránce žáka v Přehledu.")]),
      a.students?.length ? h("p", { class: "muted small" }, "Kdo už má svůj osobní odkaz, najde tam úkol sám.") : null,
    ),
    h("a", { href: "/admin", "data-link": true, class: "button primary" }, "Zpět na přehled"),
  );
}
