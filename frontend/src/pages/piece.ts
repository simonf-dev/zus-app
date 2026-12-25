import { api } from "../api";
import { action, go, h, tempoText } from "../dom";
import { plainScore, scoreFrame } from "../result-view";
import type { Piece, Pieces } from "../types";

/** Pole pro nové noty; stejná v přehledu i při zadávání úkolu. */
export function pieceFields() {
  const file = h("input", { type: "file", name: "musicxml", required: true, accept: ".musicxml,.xml,.mxl,.pdf,application/vnd.recordare.musicxml+xml,application/pdf" });
  const title = h("input", { name: "title", required: true, maxlength: 200, placeholder: "Wohlfahrt op. 45 č. 1" });
  const sample = h("input", { type: "file", name: "sample", accept: "audio/*" });
  return h("div", {}, h("label", {}, "Název skladby", title), h("label", {}, "Noty (MusicXML nebo PDF)", file, h("span", { class: "small muted field-note" }, "MusicXML appka hodnotí. U PDF se žák jen nahraje a poslechnete si to sami.")), h("label", {}, "Ukázka, jak to má znít (nepovinné, zvuk)", sample));
}

/** Karta v přehledu: moje skladby, přidání a obecná knihovna. */
export function piecesCard(p: Pieces) {
  const err = h("div", { class: "error", role: "alert" });
  const submit = h("button", { type: "submit", class: "primary" }, "Uložit skladbu");
  const cancel = h("button", { type: "button" }, "Zrušit");
  cancel.addEventListener("click", () => {
    form.reset();
    err.textContent = "";
    form.closest("details")!.open = false;
  });
  const form = h("form", {}, pieceFields(), err, h("div", { class: "row" }, submit, cancel));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    err.textContent = "";
    submit.disabled = true;
    try {
      const { id } = await api.createPiece(new FormData(form));
      go(`/skladba/${id}`);
    } catch (ex) {
      err.textContent = (ex as Error).message;
      submit.disabled = false;
    }
  });
  return h(
    "div",
    { class: "card" },
    h("h2", {}, "Moje skladby"),
    ...(p.mine.length ? p.mine.map(item) : [h("p", { class: "muted" }, "Zatím žádná vlastní skladba.")]),
    h("details", { class: "fold" }, h("summary", {}, "Přidat skladbu"), form),
    h("details", { class: "fold" }, h("summary", {}, `Obecná knihovna (${p.library.length})`), ...p.library.map(item)),
  );
}

function item(p: Piece) {
  const meta = [p.composer, tempoText(p.tempo_bpm), p.pdf && "PDF, bez hodnocení", p.has_sample && "s ukázkou"].filter(Boolean).join(" · ");
  return h("div", { class: "item" }, h("div", {}, h("a", { href: `/skladba/${p.id}`, "data-link": true }, p.title), h("div", { class: "small muted" }, meta)));
}

export async function piecePage(root: HTMLElement, id: string) {
  const p = await api.piece(id);
  const sheet = await api.pieceSheet(id, p.pages ?? 0);
  document.title = `${p.title} – Cvičení ZUŠ`;
  const score = scoreFrame({ title: p.title });
  root.replaceChildren(
    h("a", { href: "/", "data-link": true, class: "back" }, "← Přehled"),
    h("h1", {}, p.title),
    h("div", { class: "muted" }, [p.composer, tempoText(p.tempo_bpm), p.pages && "noty v PDF, jen k nahrávání bez hodnocení"].filter(Boolean).join(" · ")),
    p.mine ? sampleCard(root, p) : "",
    score.el,
    p.mine
      ? h(
          "div",
          { class: "row end" },
          action(
            "Smazat skladbu",
            async () => {
              await api.deletePiece(id);
              go("/");
            },
            `Smazat skladbu „${p.title}“? Už zadané úkoly žákům zůstanou, jen bez zvukové ukázky.`,
          ),
        )
      : "",
  );
  await plainScore(score, sheet);
}

function sampleCard(root: HTMLElement, p: Piece) {
  const err = h("div", { class: "error", role: "alert" });
  const file = h("input", { type: "file", accept: "audio/*", required: true, "aria-label": "Zvukový soubor" });
  const send = h("button", { type: "submit" }, p.has_sample ? "Nahradit" : "Nahrát ukázku");
  const form = h("form", { class: "inline" }, file, send, err);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    send.disabled = true;
    try {
      await api.setSample(p.id, file.files![0]);
      await piecePage(root, p.id);
    } catch (ex) {
      err.textContent = (ex as Error).message;
      send.disabled = false;
    }
  });
  const remove = async () => {
    await api.deleteSample(p.id);
    await piecePage(root, p.id);
  };
  return h(
    "div",
    { class: "card" },
    h("h2", {}, "Ukázka, jak to má znít"),
    ...(p.has_sample
      ? [h("audio", { controls: true, preload: "metadata", src: `${api.pieceSampleUrl(p.id)}?${Date.now()}`, class: "player" }), action("Smazat ukázku", remove, "Smazat ukázku?")]
      : [h("p", { class: "muted" }, "Žák si ji pustí u úkolu před hraním. Stačí nahrávka z mobilu.")]),
    form,
  );
}
