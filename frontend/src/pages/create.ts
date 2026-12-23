import { api } from "../api";
import { copyText, formatDate, h, store } from "../dom";

export interface SavedAssignment {
  title: string;
  teacher_url: string;
  student_url: string;
  created_at: string;
}
export const myAssignments = store<SavedAssignment[]>("zus.assignments", []);

export function createPage(root: HTMLElement) {
  const err = h("div", { class: "error", role: "alert" });
  const file = h("input", { type: "file", name: "musicxml", accept: ".musicxml,.xml,.mxl,application/vnd.recordare.musicxml+xml", required: true });
  const preset = h(
    "select",
    { name: "preset" },
    h("option", { value: "beginner" }, "Začátečník (intonace ±25 c v pořádku, chyba nad 45 c)"),
    h("option", { value: "advanced" }, "Pokročilý (±15 c v pořádku, chyba nad 30 c)"),
  );
  const okIn = h("input", { type: "number", name: "cents_ok", min: 5, max: 60, step: 1, placeholder: "podle předvolby" });
  const errIn = h("input", { type: "number", name: "cents_err", min: 10, max: 100, step: 1, placeholder: "podle předvolby" });
  const submit = h("button", { type: "submit", class: "primary" }, "Vytvořit úkol");

  const form = h(
    "form",
    { class: "card" },
    h("h2", {}, "Nový úkol"),
    h("label", {}, "Název úkolu", h("input", { name: "title", required: true, maxlength: 200, placeholder: "Wohlfahrt op. 45 č. 1, tempo 80" })),
    h("label", {}, "Noty (MusicXML: .musicxml, .xml nebo .mxl)", file),
    h("label", {}, "Tempo (dob za minutu)", h("input", { type: "number", name: "tempo_bpm", min: 20, max: 300, step: 1, placeholder: "z not, jinak 80" })),
    h("label", {}, "Přísnost", preset),
    h(
      "details",
      {},
      h("summary", {}, "Vlastní prahy intonace"),
      h("div", { class: "row" }, h("label", {}, "V pořádku do (centů)", okIn), h("label", {}, "Chyba nad (centů)", errIn)),
    ),
    err,
    submit,
  );

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    err.textContent = "";
    submit.disabled = true;
    submit.textContent = "Nahrávám noty…";
    const fd = new FormData(form);
    for (const k of ["tempo_bpm", "cents_ok", "cents_err"]) if (!fd.get(k)) fd.delete(k);
    try {
      const a = await api.createAssignment(fd);
      const saved = myAssignments.get();
      saved.unshift({ title: a.title, teacher_url: a.teacher_url!, student_url: a.student_url, created_at: a.created_at });
      myAssignments.set(saved.slice(0, 50));
      showCreated(root, a.title, a.student_url, a.teacher_url!);
    } catch (ex) {
      err.textContent = (ex as Error).message;
    } finally {
      submit.disabled = false;
      submit.textContent = "Vytvořit úkol";
    }
  });

  const saved = myAssignments.get();
  root.replaceChildren(
    h("p", { class: "lead" }, "Nahrajte noty a pošlete žákovi odkaz. Žák se na mobilu nahraje a appka ukáže, které takty má procvičit."),
    form,
    saved.length
      ? h(
          "div",
          { class: "card" },
          h("h2", {}, "Moje úkoly na tomto zařízení"),
          h("ul", { class: "plain" }, ...saved.map((s) => h("li", {}, h("a", { href: s.teacher_url }, s.title), " ", h("span", { class: "muted small" }, formatDate(s.created_at))))),
        )
      : "",
  );
}

function linkRow(label: string, url: string, note: string) {
  const btn = h("button", { type: "button" }, "Kopírovat");
  btn.addEventListener("click", () => copyText(url, btn));
  return h("div", { class: "link-row" }, h("div", { class: "small muted" }, label), h("div", { class: "link" }, h("a", { href: url }, url), btn), h("div", { class: "small muted" }, note));
}

function showCreated(root: HTMLElement, title: string, studentUrl: string, teacherUrl: string) {
  root.replaceChildren(
    h(
      "div",
      { class: "card" },
      h("h2", {}, `Úkol „${title}“ je připravený`),
      linkRow("Odkaz pro žáka", studentUrl, "Pošlete žákovi (nebo rodičům). Kdo má odkaz, může se nahrát."),
      linkRow("Odkaz pro vás", teacherUrl, "Zde uvidíte všechny nahrávky. Odkaz si uložte – jinak ho nejde obnovit."),
      h("p", {}, h("a", { href: teacherUrl, class: "button primary" }, "Otevřít přehled úkolu")),
    ),
  );
}
