import { api } from "../api";
import { action, formatDate, formatDuration, go, formatDay, goalBar, h, tempoText } from "../dom";
import { audioView, plainScore, resultView, scoreFrame } from "../result-view";
import type { TeacherTask } from "../types";
import { reviewText } from "./lesson";
import { planFields, ratingData, ratingFields, ratingText } from "./rating";
import { progressCard } from "./progress";
import { recordingList, refreshWhilePending } from "./recordings";

/** Úkol jednoho žáka: plnění, nahrávky, nastavení. */
export async function teacherPage(root: HTMLElement, token: string): Promise<void> {
  const a = await api.teacherTask(token);
  const reload = () => teacherPage(root, token);
  const home = a.student ? `/admin/zak/${a.student.id}` : "/";
  document.title = `${a.title} – ${a.student?.name ?? "Cvičení ZUŠ"}`;
  const goal = a.ended_at ? h("p", { class: "muted" }, `Úkol skončil ${formatDay(a.ended_at)}.`) : goalBar(a);
  const toggle = action(a.ended_at ? "Vrátit mezi platné" : "Ukončit úkol", async () => {
    await api.endAssignment(token, !a.ended_at);
    await reload();
  });
  const remove = async () => {
    await api.deleteAssignment(token);
    go(home);
  };
  root.replaceChildren(
    h("a", { href: home, "data-link": true, class: "back" }, `← ${a.student?.name ?? "Přehled"}`),
    h("h1", {}, a.title),
    h("div", { class: "muted facts" }, [tempoText(a.tempo_bpm), a.pages ? "noty v PDF, jen nahrávání bez hodnocení" : ratingText(a)].filter(Boolean).join(" · ")),
    h("div", { class: "card" }, h("h2", {}, "Kolikrát zahráno"), goal ?? h("p", {}, `${a.played}× od poslední hodiny. Cíl nastavíte níže.`), ...a.history.map((x) => h("div", { class: "past small" }, h("span", { class: "muted" }, `Hodina ${formatDay(x.held_at)}`), h("span", {}, reviewText(x))))),
    progressCard(a.submissions) ?? "",
    h("div", { class: "card" }, h("h2", {}, "Nahrávky"), recordingList(a.submissions, {}, "Zatím žádná nahrávka.")),
    settings(token, a, reload),
    h("div", { class: "row end" }, toggle, action("Smazat úkol", remove, `Smazat úkol „${a.title}“ i s nahrávkami (${a.submissions.length})? Nejde to vrátit.`)),
  );
  refreshWhilePending(root, a.submissions, () => void reload());
}

/** Jedna nahrávka: výsledek a komentář. */
export async function recordingPage(root: HTMLElement, token: string, id: string): Promise<void> {
  const [a, s] = await Promise.all([api.teacherTask(token), api.submission("teacher", token, id)]);
  const sheet = await api.sheet("teacher", token, a.pages);
  document.title = `${a.title} – nahrávka`;
  const base = `/ucitel/${encodeURIComponent(token)}`;
  void api.viewed(token, id, true).catch(() => {});
  const body = h("div");
  const head = h(
    "div",
    { class: "muted small" },
    `${a.student?.name ?? "Bez jména"} · nahráno ${formatDate(s.created_at)} · délka ${formatDuration(s.duration_s)}`,
    a.pages ? null : h("div", {}, ratingText(a)),
    s.starred ? h("div", { class: "picked" }, h("span", { class: "badge star" }, "★ žák ji vybral")) : null,
  );
  const remove = async () => {
    await api.deleteSubmission(token, id);
    go(base);
  };
  root.replaceChildren(
    h("a", { href: base, "data-link": true, class: "back" }, "← Úkol a všechny nahrávky"),
    h("h1", {}, a.title),
    h("div", { class: "card" }, head, body, h("div", { class: "row end" }, action("Smazat nahrávku", remove, "Opravdu smazat tuto nahrávku? Nejde to vrátit."))),
    commentForm(token, id, s.comment ?? ""),
  );
  if (s.status === "done" && (s.result?.audio_only || typeof sheet !== "string")) {
    const frame = scoreFrame({ title: a.title });
    const listen = h("div");
    audioView(listen, api.audioUrl("teacher", token, id));
    body.append(listen, frame.el);
    await plainScore(frame, sheet);
  } else if (s.status === "done" && s.result) {
    const i = a.submissions.findIndex((x) => x.id === id);
    const prev = i < 0 ? undefined : a.submissions.slice(i + 1).find((x) => x.status === "done" && !x.mismatch);
    const old = prev && (await api.submission("teacher", token, prev.id).catch(() => null));
    await resultView(body, sheet as string, s.result, api.audioUrl("teacher", token, id), old?.result ? { label: formatDate(old.created_at), result: old.result } : null, { title: a.title });
  }
  else body.append(h("p", {}, s.status === "failed" ? s.error || "Analýza selhala." : "Nahrávka se ještě vyhodnocuje. Obnovte stránku za chvíli."));
}

function settings(token: string, a: TeacherTask, reload: () => Promise<void>) {
  const save = h("button", { type: "submit", class: "primary" }, "Uložit");
  const err = h("div", { class: "error", role: "alert" });
  const form = h("form", {}, ...planFields(a), ...(a.pages ? [] : [...ratingFields(a), h("p", { class: "muted small" }, "Když změníte přísnost nebo tempo, nahrávky se samy přehodnotí.")]), err, save);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    save.disabled = true;
    try {
      await api.setRating(token, a.pages ? withPreset(ratingData(form), a) : ratingData(form));
      await reload();
      window.scrollTo(0, 0);
    } catch (ex) {
      err.textContent = (ex as Error).message;
      save.disabled = false;
    }
  });
  return h("div", { class: "card" }, h("h2", {}, "Nastavení úkolu"), a.student ? h("p", { class: "muted small" }, `Platí jen pro žáka ${a.student.name}.`) : null, form);
}

/** Úkol s PDF nemá pole pro přísnost, server ji ale čeká. */
function withPreset(fd: FormData, a: TeacherTask) {
  fd.set("preset", a.preset);
  return fd;
}

function commentForm(token: string, id: string, comment: string) {
  const text = h("textarea", { rows: 4, maxlength: 2000, "aria-label": "Komentář", placeholder: "Co se povedlo a co příště zlepšit…" }, comment);
  const msg = h("span", { class: "small muted", role: "status" });
  const form = h("form", { class: "card" }, h("h2", {}, "Komentář pro žáka"), text, h("div", { class: "row center start" }, h("button", { type: "submit", class: "primary" }, "Uložit komentář"), msg));
  text.addEventListener("input", () => (msg.textContent = ""));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api.comment(token, id, text.value);
      msg.textContent = text.value.trim() ? "Uloženo, žák ho uvidí u nahrávky." : "Komentář je smazaný.";
    } catch (ex) {
      msg.textContent = (ex as Error).message;
    }
  });
  return form;
}
