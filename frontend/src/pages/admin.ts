import { api } from "../api";
import { action, copyText, formatDate, formatDuration, go, formatDay, goalBar, h, plural, tempoText } from "../dom";
import type { Login, Me, Overview, Piece, StudentDetail } from "../types";
import { lessonsCard } from "./lesson";
import { pieceFields, piecesCard } from "./piece";
import { badgesCard } from "./progress";
import { levelName, planFields, ratingData, ratingFields } from "./rating";
import { recordingList, refreshWhilePending } from "./recordings";

// --- přehled: žáci, jejich nahrávky, moje skladby -----------------------------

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
  root.replaceChildren(
    h("h1", {}, "Přehled"),
    me.default_password ? h("p", { class: "notice" }, "Máte výchozí heslo, které může kdokoli uhodnout. ", h("a", { href: "/ucet", "data-link": true }, "Změnit heslo")) : "",
    h("div", { class: "card" }, h("h2", {}, "Žáci"), ...(o.students.length ? o.students.map(studentItem) : [h("p", { class: "muted" }, "Zatím žádný žák. Přidejte prvního.")]), addStudent()),
    h("div", { class: "card" }, h("h2", {}, "Poslední nahrávky"), recordingList(o.recent, { student: true, title: true }, "Zatím nikdo nic nenahrál."), o.recent.length ? null : demo),
    piecesCard(o.pieces),
  );
  refreshWhilePending(root, o.recent, () => void load());
}

function studentItem(s: Overview["students"][number]) {
  const goals = s.goals.filter((g) => g.goal);
  const target = goals.reduce((n, g) => n + g.goal!, 0);
  // co je u jedné skladby navíc, nenahrazuje jinou
  const done = goals.reduce((n, g) => n + Math.min(g.goal!, g.played), 0);
  const meta = [s.next_date && `hodina ${formatDay(s.next_date)}`, plural(s.goals.length, "úkol", "úkoly", "úkolů"), s.last_submission_at ? `hrál(a) ${formatDate(s.last_submission_at)}` : "zatím nic nenahráno"].filter(Boolean).join(" · ");
  return h(
    "div",
    { class: "item" },
    h("div", {}, h("a", { href: `/admin/zak/${s.id}`, "data-link": true }, s.name), h("div", { class: "small muted" }, meta)),
    target ? h("span", { class: `badge ${done >= target ? "good" : ""}` }, `zahráno ${done} z ${target}`) : null,
  );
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

// --- jeden žák --------------------------------------------------------------

export async function studentAdminPage(root: HTMLElement, id: string): Promise<void> {
  const reload = () => studentAdminPage(root, id);
  const path = location.pathname;
  const d = await api.student(id);
  if (location.pathname !== path) return;
  const { student: s, submissions: subs } = d;
  document.title = `${s.name} – Cvičení ZUŠ`;
  const total = subs.reduce((sum, r) => sum + (r.duration_s || 0), 0);
  const active = d.assignments.filter((a) => !a.ended_at);
  const ended = d.assignments.filter((a) => a.ended_at);
  const remove = async () => {
    await api.deleteStudent(id);
    go("/");
  };

  const isNew = fresh?.id === id; // nový žák: nejdřív mu poslat přihlášení
  const creds = credentials(s);
  root.replaceChildren(
    h("a", { href: "/", "data-link": true, class: "back" }, "← Přehled"),
    h("h1", {}, s.name),
    h("div", { class: "muted" }, [d.lessons.length && `minulá hodina ${formatDay(d.lessons[0].held_at)}`, d.lessons[0]?.next_date && `příští ${formatDay(d.lessons[0].next_date)}`].filter(Boolean).join(" · ")),
    h("div", { class: "muted small" }, subs.length ? `${plural(subs.length, "nahrávka", "nahrávky", "nahrávek")} · celkem ${formatDuration(total)}` : "Zatím nic nenahráno"),
    isNew ? creds : "",
    h("div", { class: "inline" }, h("a", { href: `/admin/zak/${id}/hodina`, "data-link": true, class: "button primary" }, "Zapsat hodinu")),
    h("div", { class: "card" }, h("h2", {}, "Úkoly do příští hodiny"), ...(active.length ? active.map(assigned) : [h("p", { class: "muted" }, "Teď žádný úkol.")]), assignForm(d, reload), ended.length ? h("details", { class: "fold" }, h("summary", {}, `Ukončené úkoly (${ended.length})`), ...ended.map(assigned)) : null),
    lessonsCard(d.lessons, reload),
    h("div", { class: "card" }, h("h2", {}, "Nahrávky"), recordingList(subs, { title: true }, "Zatím žádná nahrávka.")),
    badgesCard(d.badges),
    isNew ? "" : creds,
    h("div", { class: "row end" }, action("Smazat žáka", remove, `Smazat žáka ${s.name} i s jeho úkoly a nahrávkami (${subs.length})? Nejde to vrátit.`)),
  );
  refreshWhilePending(root, subs, () => void reload());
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
  const meta = `${a.pages ? "PDF, bez hodnocení" : levelName(a.preset)} · ${a.tempo_bpm ? `${tempoText(a.tempo_bpm)} · ` : ""}${a.n_submissions ? `naposledy ${formatDate(a.last_submission_at!)}` : "zatím nenahráno"}`;
  return h("div", { class: "item" }, h("div", {}, h("a", { href: `/ucitel/${encodeURIComponent(a.teacher_token)}`, "data-link": true }, a.title), h("div", { class: "small muted" }, meta), a.ended_at ? null : goalBar(a)));
}

/** Zadání úkolu tomuhle žákovi, rovnou na jeho stránce. Stačí vybrat skladbu, zbytek je předvyplněný. */
function assignForm(d: StudentDetail, reload: () => Promise<void>) {
  const option = (p: Piece) => h("option", { value: p.id }, p.pdf ? `${p.title} (PDF, bez hodnocení)` : p.title);
  const piece = h(
    "select",
    { name: "piece" },
    d.pieces.mine.length ? h("optgroup", { label: "Moje skladby" }, ...d.pieces.mine.map(option)) : null,
    h("optgroup", { label: "Obecná knihovna" }, ...d.pieces.library.map(option)),
    h("option", { value: "" }, "+ Nahrát nové noty"),
  );
  const fresh = h("fieldset", { class: "sub", hidden: true, disabled: true }, pieceFields());
  const rating = h("div", {}, ...ratingFields());
  const isPdf = () => (piece.value ? !!d.pieces.mine.find((p) => p.id === piece.value)?.pdf : /\.pdf$/i.test(fresh.querySelector<HTMLInputElement>("[name=musicxml]")!.files?.[0]?.name ?? ""));
  const sync = () => {
    fresh.hidden = fresh.disabled = !!piece.value;
    rating.hidden = isPdf(); // PDF se nehodnotí
  };
  piece.addEventListener("change", sync);
  fresh.addEventListener("change", sync);
  sync();
  const err = h("div", { class: "error", role: "alert" });
  const submit = h("button", { type: "submit", class: "primary" }, "Zadat úkol");
  const cancel = h("button", { type: "button" }, "Zrušit");
  cancel.addEventListener("click", () => {
    history.replaceState(null, "", location.pathname);
    void reload();
  });
  const form = h("form", {}, h("label", {}, "Skladba", piece), fresh, ...planFields(), rating, err, h("div", { class: "row" }, submit, cancel));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    err.textContent = "";
    submit.disabled = true;
    const data = ratingData(form);
    try {
      if (!piece.value) {
        data.set("piece", (await api.createPiece(new FormData(form))).id);
        for (const k of ["title", "musicxml", "sample"]) data.delete(k);
      }
      await api.assign(d.student.id, data);
      history.replaceState(null, "", location.pathname);
      await reload();
    } catch (ex) {
      err.textContent = (ex as Error).message;
      submit.disabled = false;
    }
  });
  // po zápisu hodiny je formulář rovnou otevřený
  return h("details", { class: "fold", open: location.search === "?novy" }, h("summary", {}, "Zadat nový úkol"), form);
}
