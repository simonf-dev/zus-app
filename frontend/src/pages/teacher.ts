import { api } from "../api";
import { formatDate, formatDuration, h } from "../dom";
import { resultView } from "../result-view";
import { studentLinks } from "./create";
import { ratingData, ratingFields, ratingText } from "./rating";
import type { Assignment, SubmissionSummary } from "../types";

const STATUS_TEXT: Record<string, string> = { queued: "čeká", processing: "vyhodnocuje se", failed: "chyba" };

export async function teacherPage(root: HTMLElement, token: string, submissionId?: string) {
  let a: Assignment;
  try {
    a = await api.assignment("teacher", token);
  } catch (e) {
    root.replaceChildren(h("div", { class: "card error" }, (e as Error).message));
    return;
  }
  document.title = `${a.title} – přehled`;
  const base = `/ucitel/${encodeURIComponent(token)}`;

  if (submissionId) {
    const back = h("a", { href: base, "data-link": true, class: "back" }, "← Všechny nahrávky");
    const card = h("div", { class: "card" }, h("div", { class: "spinner" }));
    root.replaceChildren(back, h("h1", {}, a.title), card);
    const [s, xml] = await Promise.all([api.submission("teacher", token, submissionId), api.score("teacher", token)]);
    const sub = a.submissions?.find((x) => x.id === submissionId);
    const head = h("div", { class: "muted small" }, `${sub?.student_name || "Bez jména"} · nahráno ${formatDate(s.created_at)} · délka ${formatDuration(s.duration_s)}`);
    if (s.status !== "done" || !s.result) {
      card.replaceChildren(head, h("p", {}, s.status === "failed" ? s.error || "Analýza selhala." : "Nahrávka se ještě vyhodnocuje. Obnovte stránku za chvíli."));
      return;
    }
    const body = h("div");
    const del = h("button", { type: "button", class: "danger small" }, "Smazat nahrávku");
    del.addEventListener("click", async () => {
      if (!confirm("Opravdu smazat tuto nahrávku? Nejde to vrátit.")) return;
      await api.deleteSubmission(token, submissionId);
      history.pushState(null, "", base);
      dispatchEvent(new PopStateEvent("popstate"));
    });
    card.replaceChildren(head, body, h("div", { class: "row end" }, del));
    await resultView(body, xml, s.result, api.audioUrl("teacher", token, submissionId));
    return;
  }

  const subs = a.submissions || [];
  root.replaceChildren(
    h("h1", {}, a.title),
    h("div", { class: "muted" }, `Tempo ${Math.round(a.tempo_bpm)} · ${ratingText(a)}`),
    h(
      "div",
      { class: "card" },
      h("h2", {}, `Nahrávky (${subs.length})`),
      subs.length ? table(subs, base) : h("p", { class: "muted" }, "Zatím žádná nahrávka. Pošlete žákovi odkaz."),
    ),
    h("div", { class: "card" }, h("h2", {}, "Zadáno žákům"), ...(a.students?.length ? studentLinks(a.students) : [h("p", { class: "muted" }, "Zatím nikomu.")])),
    settings(root, token, a),
  );
  if (subs.some((s) => s.status === "queued" || s.status === "processing")) {
    const shown = root.firstChild;
    const tick = () => {
      if (root.firstChild !== shown) return;
      if (root.querySelector("form")?.contains(document.activeElement)) setTimeout(tick, 3000);
      else void teacherPage(root, token);
    };
    setTimeout(tick, 3000);
  }
}

function settings(root: HTMLElement, token: string, a: Assignment) {
  const n = a.submissions?.length || 0;
  const save = h("button", { type: "submit", class: "primary" }, n ? "Uložit a přehodnotit nahrávky" : "Uložit");
  const err = h("div", { class: "error", role: "alert" });
  const form = h("form", { class: "card" }, h("h2", {}, "Nastavení hodnocení"), ...ratingFields(a), err, save);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    save.disabled = true;
    try {
      await api.setRating(token, ratingData(form));
      await teacherPage(root, token);
      window.scrollTo(0, 0);
    } catch (ex) {
      err.textContent = (ex as Error).message;
      save.disabled = false;
    }
  });
  return form;
}

function table(subs: SubmissionSummary[], base: string) {
  return h(
    "table",
    { class: "subs" },
    h("thead", {}, h("tr", {}, h("th", {}, "Žák"), h("th", {}, "Kdy"), h("th", {}, "Délka"), h("th", {}, "Souhrn"))),
    h(
      "tbody",
      {},
      ...subs.map((s) =>
        h(
          "tr",
          {},
          h("td", {}, s.student_name || "Bez jména"),
          h("td", {}, h("a", { href: `${base}/nahravka/${s.id}`, "data-link": true }, formatDate(s.created_at))),
          h("td", {}, formatDuration(s.duration_s)),
          h("td", {}, s.status === "done" ? s.summary || "" : h("span", { class: s.status === "failed" ? "error" : "muted" }, STATUS_TEXT[s.status] || s.status)),
        ),
      ),
    ),
  );
}
