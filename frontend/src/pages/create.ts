import { api } from "../api";
import { go, h } from "../dom";
import type { Assignment, Piece, Student } from "../types";
import { planFields, ratingData, ratingFields } from "./rating";

export async function createPage(root: HTMLElement, studentId: string | null): Promise<void> {
  document.title = "Nový úkol – Cvičení ZUŠ";
  const [o, pieces] = await Promise.all([api.overview(), api.library()]);
  render(root, o.students, pieces, studentId);
}

function render(root: HTMLElement, students: Student[], pieces: Piece[], studentId: string | null) {
  const err = h("div", { class: "error", role: "alert" });
  const file = h("input", { type: "file", name: "musicxml", accept: ".musicxml,.xml,.mxl,application/vnd.recordare.musicxml+xml", required: true });
  const title = h("input", { name: "title", required: true, maxlength: 200, placeholder: "Wohlfahrt op. 45 č. 1" });
  const tempo = h("input", { type: "number", name: "tempo_bpm", min: 20, max: 300, step: 1, placeholder: "z not, jinak 80" });
  const fileLabel = h("label", {}, "Soubor s notami (MusicXML: .musicxml, .xml nebo .mxl)", file);
  const piece = h("select", { name: "library" }, h("option", { value: "" }, "Vlastní soubor"), ...pieces.map((p) => h("option", { value: p.id }, `${p.title} – ${p.composer}`)));
  let filled = "";
  piece.addEventListener("change", () => {
    const p = pieces.find((x) => x.id === piece.value);
    fileLabel.hidden = !!p;
    file.required = !p;
    if (p) file.value = "";
    // název doplnit, jen když ho učitel nepřepsal
    if (!title.value || title.value === filled) title.value = filled = p?.title ?? "";
    tempo.placeholder = p ? `z not: ${p.tempo_bpm}` : "z not, jinak 80";
  });
  const submit = h("button", { type: "submit", class: "primary" }, "Vytvořit úkol");

  const form = h(
    "form",
    { class: "card" },
    h("label", {}, "Skladba", piece),
    fileLabel,
    h("label", {}, "Název úkolu", title),
    h("label", {}, "Tempo (dob za minutu)", tempo),
    h("label", {}, "Ukázka, jak to má znít (nepovinné, zvukový soubor)", h("input", { type: "file", name: "sample", accept: "audio/*" })),
    ...ratingFields(),
    ...planFields(),
    h(
      "fieldset",
      {},
      h("legend", {}, "Komu úkol zadat"),
      students.length
        ? h("div", { class: "checks" }, ...[...students].sort((a, b) => a.name.localeCompare(b.name, "cs")).map((s) => h("label", {}, h("input", { type: "checkbox", name: "students", value: s.id, checked: s.id === studentId }), s.name)))
        : h("p", { class: "muted small" }, "Zatím nemáte žádné žáky. Přidáte je v ", h("a", { href: "/", "data-link": true }, "Přehledu"), ", úkol jim zadáte i později."),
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
      const a = await api.createAssignment(fd);
      if (studentId && a.students?.length === 1 && a.students[0].id === studentId) go(`/admin/zak/${studentId}`);
      else showCreated(root, a);
    } catch (ex) {
      err.textContent = (ex as Error).message;
    } finally {
      submit.disabled = false;
      submit.textContent = "Vytvořit úkol";
    }
  });

  root.replaceChildren(h("h1", {}, "Nový úkol"), h("p", { class: "lead" }, "Vyberte skladbu nebo nahrajte vlastní noty a zadejte je žákům. Žák se na mobilu nahraje a appka ukáže, které takty má procvičit."), form);
}

function showCreated(root: HTMLElement, a: Assignment) {
  root.replaceChildren(
    h("h1", {}, "Úkol je připravený"),
    h("p", { class: "lead" }, a.title),
    h("div", { class: "card" }, h("h2", {}, "Zadáno žákům"), ...studentNames(a.students), a.students?.length ? h("p", { class: "muted small" }, "Po přihlášení ho najdou mezi svými úkoly.") : null),
    h("a", { href: "/", "data-link": true, class: "button primary" }, "Zpět na přehled"),
  );
}

export function studentNames(students: Assignment["students"]) {
  if (!students?.length) return [h("p", { class: "muted" }, "Zatím nikomu. Zadáte ho na stránce žáka.")];
  return students.map((s) => h("div", { class: "item" }, h("div", {}, h("a", { href: `/admin/zak/${s.id}`, "data-link": true }, s.name))));
}
