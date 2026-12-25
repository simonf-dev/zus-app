import { api } from "../api";
import { formatDate, formatDuration, h, perWeekText } from "../dom";
import { resultView } from "../result-view";
import { studentNames } from "./create";
import { planFields, ratingData, ratingFields, ratingText } from "./rating";
import type { Assignment, SubmissionSummary } from "../types";

const STATUS_TEXT: Record<string, string> = { queued: "čeká", processing: "vyhodnocuje se", failed: "chyba" };

export async function teacherPage(root: HTMLElement, token: string, submissionId?: string) {
  const a = await api.assignment("teacher", token);
  document.title = `${a.title} – přehled`;
  const base = `/ucitel/${encodeURIComponent(token)}`;

  if (submissionId) {
    const back = h("a", { href: base, "data-link": true, class: "back" }, "← Všechny nahrávky");
    const card = h("div", { class: "card" }, h("div", { class: "spinner" }));
    root.replaceChildren(back, h("h1", {}, a.title), card, commentForm(token, submissionId, a.submissions?.find((x) => x.id === submissionId)?.comment ?? ""));
    const [s, xml] = await Promise.all([api.submission("teacher", token, submissionId), api.score("teacher", token)]);
    const sub = a.submissions?.find((x) => x.id === submissionId);
    const head = h("div", { class: "muted small" }, `${sub?.student_name || "Bez jména"} · nahráno ${formatDate(s.created_at)} · délka ${formatDuration(s.duration_s)}`, s.starred ? h("div", { class: "picked" }, h("span", { class: "badge star" }, "★ žák ji vybral jako nejlepší")) : null);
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
    h("div", { class: "muted" }, `Tempo ${Math.round(a.tempo_bpm)} · ${ratingText(a)}${a.per_week ? ` · ${perWeekText(a.per_week)}` : ""}`),
    h(
      "div",
      { class: "card" },
      h("h2", {}, `Nahrávky (${subs.length})`),
      subs.length ? table(subs, base) : h("p", { class: "muted" }, "Zatím žádná nahrávka. Žák se nahraje po přihlášení."),
    ),
    h("div", { class: "card" }, h("h2", {}, "Zadáno žákům"), ...studentNames(a.students)),
    sample(root, token, a),
    settings(root, token, a),
  );
  if (subs.some((s) => s.status === "queued" || s.status === "processing")) {
    const shown = root.firstChild;
    const tick = () => {
      if (root.firstChild !== shown) return;
      if (root.contains(document.activeElement) && document.activeElement!.matches("input, select, textarea")) setTimeout(tick, 3000);
      else void teacherPage(root, token);
    };
    setTimeout(tick, 3000);
  }
}

function settings(root: HTMLElement, token: string, a: Assignment) {
  const save = h("button", { type: "submit", class: "primary" }, "Uložit");
  const err = h("div", { class: "error", role: "alert" });
  const form = h("form", { class: "card" }, h("h2", {}, "Nastavení úkolu"), ...planFields(a), ...ratingFields(a), h("p", { class: "muted small" }, "Když změníte přísnost, nahrávky se samy přehodnotí."), err, save);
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

function sample(root: HTMLElement, token: string, a: Assignment) {
  const err = h("div", { class: "error", role: "alert" });
  const file = h("input", { type: "file", accept: "audio/*", required: true, "aria-label": "Zvukový soubor" });
  const send = h("button", { type: "submit" }, a.has_sample ? "Nahradit" : "Nahrát ukázku");
  const run = async (what: () => Promise<unknown>) => {
    send.disabled = true;
    try {
      await what();
      await teacherPage(root, token);
    } catch (ex) {
      err.textContent = (ex as Error).message;
      send.disabled = false;
    }
  };
  const form = h("form", { class: "inline" }, file, send, err);
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    void run(() => api.setSample(token, file.files![0]));
  });
  const del = h("button", { type: "button", class: "danger small" }, "Smazat ukázku");
  del.addEventListener("click", () => confirm("Smazat ukázku?") && void run(() => api.deleteSample(token)));
  return h(
    "div",
    { class: "card" },
    h("h2", {}, "Ukázka, jak to má znít"),
    ...(a.has_sample ? [h("audio", { controls: true, preload: "metadata", src: `${api.sampleUrl("teacher", token)}?${Date.now()}`, class: "player" }), del] : [h("p", { class: "muted" }, "Žák si ji pustí před hraním. Stačí nahrávka z mobilu.")]),
    form,
  );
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
          h("td", {}, h("a", { href: `${base}/nahravka/${s.id}`, "data-link": true }, formatDate(s.created_at)), s.starred ? h("span", { class: "star-mark", title: "Žák ji vybral jako nejlepší" }, " ★") : null),
          h("td", {}, formatDuration(s.duration_s)),
          h("td", {}, s.status === "done" ? `${s.summary || ""}${s.comment ? " · okomentováno" : ""}` : h("span", { class: s.status === "failed" ? "error" : "muted" }, STATUS_TEXT[s.status] || s.status)),
        ),
      ),
    ),
  );
}
