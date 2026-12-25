import { api } from "../api";
import { copyText, formatDate, formatDuration, go, h, plural, practiceText } from "../dom";
import type { Login, Me, Overview, Recording, Student, StudentDetail } from "../types";
import { levelName } from "./rating";

const recordings = (n: number) => plural(n, "nahrávka", "nahrávky", "nahrávek");

// --- přehled ----------------------------------------------------------------

export async function adminPage(root: HTMLElement, me: Me): Promise<void> {
  document.title = "Přehled – Cvičení ZUŠ";
  const load = () => adminPage(root, me);
  const path = location.pathname;
  const o = await api.overview();
  if (location.pathname !== path) return;

  const demo = action("Přidat ukázku", async () => {
    await api.createDemo();
    await load();
  });
  const students = [...o.students].sort((a, b) => a.name.localeCompare(b.name, "cs"));

  root.replaceChildren(
    h("div", { class: "head" }, h("h1", {}, "Přehled"), h("div", { class: "row center" }, o.assignments.length ? null : demo, h("a", { href: "/novy", "data-link": true, class: "button primary" }, "Nový úkol"))),
    me.default_password ? h("p", { class: "notice" }, "Máte výchozí heslo, které může kdokoli uhodnout. ", h("a", { href: "/ucet", "data-link": true }, "Změnit heslo")) : "",
    h("div", { class: "stats" }, stat(students.length, "žáků"), stat(o.stats.assignments, "úkolů"), stat(o.stats.submissions, "nahrávek"), stat(o.stats.week, "za 7 dní")),
    o.to_check.length ? h("div", { class: "card" }, h("h2", {}, "Ke kontrole"), h("p", { class: "muted small" }, "Žák je vybral jako svoje nejlepší a čekají na váš komentář."), ...o.to_check.map((r) => recording(r, true))) : "",
    h("div", { class: "card" }, h("h2", {}, "Žáci"), ...listOr(students.map(studentItem), "Zatím žádný žák. Přidejte prvního."), addStudent()),
    h("div", { class: "card" }, h("h2", {}, "Poslední nahrávky"), ...listOr(o.recent.map((r) => recording(r, true)), "Zatím nikdo nic nenahrál.")),
    h("div", { class: "card" }, h("h2", {}, "Úkoly"), ...listOr(o.assignments.map((a) => task(load, a)), "Zatím žádný úkol.")),
  );
  refreshWhilePending(root, o.recent, () => void load());
}

function studentItem(s: Student) {
  const meta = `${s.username ? `jméno ${s.username}` : "bez přihlášení"} · ` + (s.n_submissions
    ? `${recordings(s.n_submissions)} · celkem ${formatDuration(s.total_s) || "0:00"} · naposledy ${formatDate(s.last_submission_at!)}`
    : "zatím nic nenahráno");
  return h("div", { class: "item" }, h("div", {}, h("a", { href: `/admin/zak/${s.id}`, "data-link": true }, s.name), h("div", { class: "small muted" }, meta)));
}

function addStudent() {
  const input = h("input", { name: "name", required: true, maxlength: 100, placeholder: "Jméno žáka", "aria-label": "Jméno žáka", autocomplete: "off" });
  const err = h("div", { class: "error small", role: "alert" });
  const form = h("form", { class: "inline" }, input, h("button", { type: "submit" }, "Přidat žáka"), err);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const { id, login } = await api.createStudent(input.value);
      fresh = { id, login };
      go(`/admin/zak/${id}`);
    } catch (ex) {
      err.textContent = (ex as Error).message;
    }
  });
  return form;
}

function task(reload: () => Promise<void>, a: Overview["assignments"][number]) {
  const del = action(
    "Smazat",
    async () => {
      await api.deleteAssignment(a.id);
      await reload();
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
  const path = location.pathname;
  const d = await api.student(id);
  if (location.pathname !== path) return;
  const { student: s, submissions: subs } = d;
  document.title = `${s.name} – Cvičení ZUŠ`;
  const total = subs.reduce((sum, r) => sum + (r.duration_s || 0), 0);

  root.replaceChildren(
    h("a", { href: "/", "data-link": true, class: "back" }, "← Přehled"),
    h("h1", {}, s.name),
    h("div", { class: "stats three" }, stat(subs.length, "nahrávek"), stat(formatDuration(total), "nahráno celkem"), stat(subs.length ? formatDate(subs[0].created_at) : "–", "naposledy")),
    credentials(d.student),
    h("div", { class: "card" }, h("h2", {}, "Zadané úkoly"), ...listOr(d.assignments.map(assigned), "Zatím žádný úkol."), assignForm(d, reload)),
    h("div", { class: "card" }, h("h2", {}, "Nahrávky"), ...listOr(subs.map((r) => recording(r, false)), "Zatím žádná nahrávka.")),
    h(
      "div",
      { class: "row end" },
      action(
        "Smazat žáka",
        async () => {
          await api.deleteStudent(id);
          go("/");
        },
        `Smazat žáka ${s.name} i s jeho nahrávkami (${subs.length})? Nejde to vrátit.`,
      ),
    ),
  );
  refreshWhilePending(root, subs, reload);
}

/** Právě vygenerované přihlášení; server zná jen otisk hesla, takže se ukáže jen jednou. */
let fresh: { id: string; login: Login } | null = null;

function credentials(s: StudentDetail["student"]) {
  const box = h("div");
  const card = h("div", { class: "card" }, h("h2", {}, "Přihlášení žáka"), box);

  function show(login: Login) {
    const text = `Ahoj, tady máš přihlášení do Cvičení ZUŠ:\n${location.origin}\nJméno: ${login.username}\nHeslo: ${login.password}`;
    const copy = h("button", { type: "button" }, "Kopírovat");
    copy.addEventListener("click", () => copyText(text, copy));
    const send = h("button", { type: "button", class: "primary" }, "Poslat");
    send.addEventListener("click", () => {
      if (navigator.share) navigator.share({ text }).catch(() => {});
      else location.href = `mailto:?subject=${encodeURIComponent("Přihlášení do Cvičení ZUŠ")}&body=${encodeURIComponent(text)}`;
    });
    box.replaceChildren(h("pre", { class: "message" }, text), h("div", { class: "row" }, send, copy), h("p", { class: "muted small" }, "Heslo se ukazuje jen teď. Když se ztratí, vygenerujete nové."));
  }

  function idle() {
    const make = h("button", { type: "button" }, s.username ? "Vygenerovat nové heslo" : "Vygenerovat přihlášení");
    make.addEventListener("click", async () => {
      if (s.username && !confirm("Vygenerovat nové heslo? Staré přestane platit a žák se bude muset přihlásit znovu.")) return;
      make.disabled = true;
      try {
        show(await api.newLogin(s.id));
      } catch (e) {
        make.disabled = false;
        alert((e as Error).message);
      }
    });
    box.replaceChildren(h("p", {}, s.username ? "Uživatelské jméno: " : "Žák se zatím nemůže přihlásit.", s.username ? h("b", {}, s.username) : null), make);
  }

  if (fresh?.id === s.id) show(fresh.login);
  else idle();
  fresh = null;
  return card;
}

function assigned(a: StudentDetail["assignments"][number]) {
  const meta = [levelName(a.preset), practiceText(a.per_week, a.practiced), `tempo ${Math.round(a.tempo_bpm)}`].filter(Boolean).join(" · ") + ` · ${a.n_submissions ? `${recordings(a.n_submissions)} · naposledy ${formatDate(a.last_submission_at!)}` : "zatím nenahráno"}`;
  return h("div", { class: "item" }, h("div", {}, h("a", { href: `/ucitel/${encodeURIComponent(a.teacher_token)}`, "data-link": true }, a.title), h("div", { class: "small muted" }, meta)));
}

function assignForm(d: StudentDetail, reload: () => void) {
  const create = h("a", { href: `/novy?zak=${d.student.id}`, "data-link": true, class: "button primary" }, "Zadat nový úkol");
  if (!d.available.length) return h("div", { class: "inline" }, create);
  const select = h("select", { "aria-label": "Úkol" }, ...d.available.map((a) => h("option", { value: a.id }, a.title)));
  const form = h("form", { class: "inline" }, create, select, h("button", { type: "submit" }, "Zadat existující"));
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
    if (root.contains(document.activeElement) && document.activeElement!.matches("input, select, textarea")) setTimeout(tick, 3000);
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
    h("div", { class: "badges" }, s.starred ? h("span", { class: "badge star" }, "★ nejlepší") : null, s.comment ? h("span", { class: "badge" }, "okomentováno") : null, h("span", { class: `badge ${cls}` }, text)),
  );
}
