import { api } from "../api";
import { copyText, formatDate, formatDuration, h, store } from "../dom";
import type { Overview } from "../types";

const savedKey = store<string>("zus-admin-key", "");

export async function adminPage(root: HTMLElement): Promise<void> {
  document.title = "Přehled – Cvičení ZUŠ";
  const key = savedKey.get();
  if (!key) return login(root);
  let o: Overview;
  try {
    o = await api.overview(key);
  } catch (e) {
    return login(root, (e as Error).message);
  }
  if (location.pathname.replace(/\/+$/, "") !== "/admin") return;
  render(root, key, o);
  if (o.stats.pending) {
    const shown = root.firstChild;
    setTimeout(() => root.firstChild === shown && void adminPage(root), 5000);
  }
}

function login(root: HTMLElement, error = "") {
  const input = h("input", { type: "password", name: "key", required: true, autocomplete: "current-password" });
  const form = h(
    "form",
    { class: "card" },
    h("h2", {}, "Přihlášení do přehledu"),
    h("label", {}, "Klíč správce", input),
    error ? h("p", { class: "error" }, error) : null,
    h("button", { type: "submit", class: "primary" }, "Přihlásit"),
  );
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    savedKey.set(input.value.trim());
    void adminPage(root);
  });
  root.replaceChildren(form);
}

function render(root: HTMLElement, key: string, o: Overview) {
  const logout = h("button", { type: "button", class: "small" }, "Odhlásit");
  logout.addEventListener("click", () => {
    savedKey.set("");
    login(root);
  });
  root.replaceChildren(
    h("div", { class: "head" }, h("h1", {}, "Přehled"), h("div", { class: "row center" }, h("a", { href: "/", class: "button primary", "data-link": true }, "Nový úkol"), logout)),
    h("div", { class: "stats" }, stat(o.stats.assignments, "úkolů"), stat(o.stats.submissions, "nahrávek celkem"), stat(o.stats.week, "za posledních 7 dní"), stat(o.stats.failed, "selhalo")),
    h(
      "div",
      { class: "card" },
      h("h2", {}, "Poslední nahrávky"),
      ...(o.recent.length ? o.recent.map(recording) : [h("p", { class: "muted" }, "Zatím nikdo nic nenahrál.")]),
    ),
    h(
      "div",
      { class: "card" },
      h("h2", {}, "Úkoly"),
      ...(o.assignments.length ? o.assignments.map((a) => task(root, key, a)) : [h("p", { class: "muted" }, "Zatím žádný úkol.")]),
    ),
  );
}

function stat(value: number, label: string) {
  return h("div", { class: "stat" }, h("b", {}, value), h("span", { class: "small muted" }, label));
}

function verdict(s: Overview["recent"][number]): [string, string] {
  if (s.status === "failed") return ["bad", "chyba"];
  if (s.status !== "done") return ["muted", "vyhodnocuje se"];
  if (s.mismatch) return ["muted", "nesedí noty"];
  if (s.measures_to_fix) return ["bad", `k opravě: ${s.measures_to_fix}`];
  if (s.measures_warn) return ["mid", `pozor: ${s.measures_warn}`];
  return ["good", "v pořádku"];
}

function recording(s: Overview["recent"][number]) {
  const [cls, text] = verdict(s);
  const meta = [formatDate(s.created_at), formatDuration(s.duration_s), s.status === "failed" ? s.error : s.summary].filter(Boolean).join(" · ");
  return h(
    "div",
    { class: "item" },
    h("div", {}, h("a", { href: `/ucitel/${encodeURIComponent(s.teacher_token)}/nahravka/${s.id}`, "data-link": true }, s.title), h("div", { class: "small muted" }, meta)),
    h("span", { class: `badge ${cls}` }, text),
  );
}

function task(root: HTMLElement, key: string, a: Overview["assignments"][number]) {
  const copy = h("button", { type: "button", class: "small" }, "Odkaz pro žáka");
  copy.addEventListener("click", () => copyText(a.student_url, copy));
  const del = h("button", { type: "button", class: "danger small" }, "Smazat");
  del.addEventListener("click", async () => {
    if (!confirm(`Smazat úkol „${a.title}“ i se všemi nahrávkami (${a.n_submissions})? Nejde to vrátit.`)) return;
    try {
      await api.deleteAssignment(key, a.id);
      await adminPage(root);
    } catch (e) {
      alert((e as Error).message);
    }
  });
  const meta = `Tempo ${Math.round(a.tempo_bpm)} · nahrávek: ${a.n_submissions} · ${a.last_submission_at ? `naposledy ${formatDate(a.last_submission_at)}` : `založeno ${formatDate(a.created_at)}`}`;
  return h(
    "div",
    { class: "item task" },
    h("div", {}, h("a", { href: `/ucitel/${encodeURIComponent(a.teacher_token!)}`, "data-link": true }, a.title), h("div", { class: "small muted" }, meta)),
    h("div", { class: "row" }, copy, del),
  );
}
