import { adminKey, api } from "../api";
import { copyText, formatDate, formatDuration, h, plural } from "../dom";
import type { Overview, Recording, Student, StudentDetail } from "../types";
import { loadAsAdmin, login } from "./login";

const recordings = (n: number) => plural(n, "nahrávka", "nahrávky", "nahrávek");

// --- přehled ----------------------------------------------------------------

export async function adminPage(root: HTMLElement): Promise<void> {
  document.title = "Přehled – Cvičení ZUŠ";
  const reload = () => void adminPage(root);
  const o = await loadAsAdmin(root, api.overview, reload);
  if (!o) return;

  const logout = h("button", { type: "button", class: "small" }, "Odhlásit");
  logout.addEventListener("click", () => {
    adminKey.set("");
    login(root, reload);
  });
  const demo = action("Přidat ukázku", async () => {
    await api.createDemo();
    await adminPage(root);
  });
  const students = [...o.students].sort((a, b) => a.name.localeCompare(b.name, "cs"));

  root.replaceChildren(
    h("div", { class: "head" }, h("h1", {}, "Přehled"), h("div", { class: "row center" }, demo, logout)),
    h("div", { class: "stats" }, stat(students.length, "žáků"), stat(o.stats.assignments, "úkolů"), stat(o.stats.submissions, "nahrávek"), stat(o.stats.week, "za 7 dní")),
    h("div", { class: "card" }, h("h2", {}, "Žáci"), ...listOr(students.map(studentItem), "Zatím žádný žák. Přidejte prvního."), addStudent()),
    h("div", { class: "card" }, h("h2", {}, "Poslední nahrávky"), ...listOr(o.recent.map((r) => recording(r, true)), "Zatím nikdo nic nenahrál.")),
    h("div", { class: "card" }, h("h2", {}, "Úkoly"), ...listOr(o.assignments.map((a) => task(root, a)), "Zatím žádný úkol.")),
  );
  refreshWhilePending(root, o.recent, reload);
}

function studentItem(s: Student) {
  const meta = s.n_submissions
    ? `${recordings(s.n_submissions)} · celkem ${formatDuration(s.total_s) || "0:00"} · naposledy ${formatDate(s.last_submission_at!)}`
    : "zatím nic nenahráno";
  return h("div", { class: "item" }, h("div", {}, h("a", { href: `/admin/zak/${s.id}`, "data-link": true }, s.name), h("div", { class: "small muted" }, meta)));
}

function addStudent() {
  const input = h("input", { name: "name", required: true, maxlength: 100, placeholder: "Jméno žáka", "aria-label": "Jméno žáka", autocomplete: "off" });
  const err = h("div", { class: "error small", role: "alert" });
  const form = h("form", { class: "inline" }, input, h("button", { type: "submit" }, "Přidat žáka"), err);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const { id } = await api.createStudent(input.value);
      go(`/admin/zak/${id}`);
    } catch (ex) {
      err.textContent = (ex as Error).message;
    }
  });
  return form;
}

function task(root: HTMLElement, a: Overview["assignments"][number]) {
  const del = action(
    "Smazat",
    async () => {
      await api.deleteAssignment(a.id);
      await adminPage(root);
    },
    `Smazat úkol „${a.title}“ i se všemi nahrávkami (${a.n_submissions})? Nejde to vrátit.`,
  );
  const names = (a.students || []).map((s) => s.name).join(", ") || "nikomu nezadáno";
  return h(
    "div",
    { class: "item" },
    h("div", {}, h("a", { href: `/ucitel/${encodeURIComponent(a.teacher_token!)}`, "data-link": true }, a.title), h("div", { class: "small muted" }, `${names} · tempo ${Math.round(a.tempo_bpm)} · ${recordings(a.n_submissions)}`)),
    del,
  );
}

// --- jeden žák --------------------------------------------------------------

export async function studentAdminPage(root: HTMLElement, id: string): Promise<void> {
  const reload = () => void studentAdminPage(root, id);
  const d = await loadAsAdmin(root, () => api.student(id), reload);
  if (!d) return;
  const { student: s, submissions: subs } = d;
  document.title = `${s.name} – Cvičení ZUŠ`;
  const total = subs.reduce((sum, r) => sum + (r.duration_s || 0), 0);
  const copy = h("button", { type: "button" }, "Kopírovat");
  copy.addEventListener("click", () => copyText(s.url, copy));

  root.replaceChildren(
    h("a", { href: "/admin", "data-link": true, class: "back" }, "← Přehled"),
    h("h1", {}, s.name),
    h("div", { class: "stats three" }, stat(subs.length, "nahrávek"), stat(formatDuration(total), "nahráno celkem"), stat(subs.length ? formatDate(subs[0].created_at) : "–", "naposledy")),
    h("div", { class: "card" }, h("h2", {}, "Nahrávky"), ...listOr(subs.map((r) => recording(r, false)), "Zatím žádná nahrávka.")),
    h("div", { class: "card" }, h("h2", {}, "Zadané úkoly"), ...listOr(d.assignments.map(assigned), "Zatím žádný úkol."), assignForm(d, reload)),
    h(
      "div",
      { class: "card" },
      h("h2", {}, "Odkaz pro žáka"),
      h("p", { class: "muted small" }, "Žák na něm najde všechny svoje úkoly a nahrává se tam. Stačí poslat jednou."),
      h("div", { class: "link" }, h("a", { href: s.url }, s.url), copy),
    ),
    h(
      "div",
      { class: "row end" },
      action(
        "Smazat žáka",
        async () => {
          await api.deleteStudent(id);
          go("/admin");
        },
        `Smazat žáka ${s.name} i s jeho nahrávkami (${subs.length})? Nejde to vrátit.`,
      ),
    ),
  );
  refreshWhilePending(root, subs, reload);
}

function assigned(a: StudentDetail["assignments"][number]) {
  const meta = `tempo ${Math.round(a.tempo_bpm)} · ${a.n_submissions ? `${recordings(a.n_submissions)} · naposledy ${formatDate(a.last_submission_at!)}` : "zatím nenahráno"}`;
  return h("div", { class: "item" }, h("div", {}, h("a", { href: `/ucitel/${encodeURIComponent(a.teacher_token)}`, "data-link": true }, a.title), h("div", { class: "small muted" }, meta)));
}

function assignForm(d: StudentDetail, reload: () => void) {
  if (!d.available.length) return h("p", {}, h("a", { href: "/", "data-link": true }, "Vytvořit nový úkol"));
  const select = h("select", { "aria-label": "Úkol" }, ...d.available.map((a) => h("option", { value: a.id }, a.title)));
  const form = h("form", { class: "inline" }, select, h("button", { type: "submit" }, "Zadat úkol"));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api.assign(d.student.id, select.value);
      reload();
    } catch (ex) {
      alert((ex as Error).message);
    }
  });
  return form;
}

// --- společné ---------------------------------------------------------------

function go(path: string) {
  history.pushState(null, "", path);
  dispatchEvent(new PopStateEvent("popstate"));
  window.scrollTo(0, 0);
}

function action(label: string, run: () => Promise<void>, question?: string) {
  const b = h("button", { type: "button", class: question ? "danger small" : "small" }, label);
  b.addEventListener("click", async () => {
    if (question && !confirm(question)) return;
    b.disabled = true;
    try {
      await run();
    } catch (e) {
      b.disabled = false;
      alert((e as Error).message);
    }
  });
  return b;
}

function listOr(items: HTMLElement[], empty: string): HTMLElement[] {
  return items.length ? items : [h("p", { class: "muted" }, empty)];
}

function stat(value: number | string, label: string) {
  return h("div", { class: "stat" }, h("b", {}, value), h("span", { class: "small muted" }, label));
}

function refreshWhilePending(root: HTMLElement, subs: Recording[], reload: () => void) {
  if (!subs.some((s) => s.status === "queued" || s.status === "processing")) return;
  const shown = root.firstChild;
  const tick = () => {
    if (root.firstChild !== shown) return;
    // nepřekreslovat pod rukama rozepsaný formulář
    if (root.contains(document.activeElement) && document.activeElement!.matches("input, select")) setTimeout(tick, 3000);
    else reload();
  };
  setTimeout(tick, 3000);
}

function verdict(s: Recording): [string, string] {
  if (s.status === "failed") return ["bad", "chyba"];
  if (s.status !== "done") return ["", "vyhodnocuje se"];
  if (s.mismatch) return ["", "nesedí noty"];
  if (s.measures_to_fix) return ["bad", `k opravě: ${s.measures_to_fix}`];
  if (s.measures_warn) return ["mid", `drobnosti: ${s.measures_warn}`];
  return ["good", "v pořádku"];
}

function recording(s: Recording, showStudent: boolean) {
  const [cls, text] = verdict(s);
  const facts = [formatDate(s.created_at), s.duration_s != null && `délka ${formatDuration(s.duration_s)}`, s.played_bpm != null && !s.mismatch && `tempo ${Math.round(s.played_bpm)}`].filter(Boolean).join(" · ");
  const title = showStudent ? `${s.student_name || "Bez jména"} – ${s.title}` : s.title;
  return h(
    "div",
    { class: "item" },
    h(
      "div",
      {},
      h("a", { href: `/ucitel/${encodeURIComponent(s.teacher_token)}/nahravka/${s.id}`, "data-link": true }, title),
      h("div", { class: "small muted" }, facts),
      h("div", { class: "small muted" }, (s.status === "failed" ? s.error : s.summary) || ""),
    ),
    h("span", { class: `badge ${cls}` }, text),
  );
}
