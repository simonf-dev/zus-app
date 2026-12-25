import { api } from "../api";
import { formatDate, formatDuration, h } from "../dom";
import type { Recording } from "../types";

const PAGE = 10;
const FILTERS: [string, string, (r: Recording) => boolean][] = [
  ["all", "Všechny", () => true],
  ["new", "Neviděné", (r) => !r.teacher_seen],
  ["star", "★ Vybrané žákem", (r) => !!r.starred],
  ["rest", "Nevybrané", (r) => !r.starred],
];
let current = "all"; // zůstane i po návratu z nahrávky

/** Seznam nahrávek s filtrem: neviděné, vybrané žákem, ostatní. */
export function recordingList(all: Recording[], show: { student?: boolean; title?: boolean }, empty: string): HTMLElement {
  if (!all.length) return h("p", { class: "muted" }, empty);
  const box = h("div");
  let limit = PAGE;
  const draw = () => {
    const subs = all.filter(FILTERS.find(([k]) => k === current)![2]);
    const chips = FILTERS.map(([key, label, test]) => {
      const b = h("button", { type: "button", class: "chip", "aria-pressed": key === current ? "true" : "false" }, `${label} (${all.filter(test).length})`);
      b.addEventListener("click", () => {
        current = key;
        limit = PAGE;
        draw();
      });
      return b;
    });
    const more = h("button", { type: "button", class: "small" }, "Zobrazit další");
    more.addEventListener("click", () => {
      limit += PAGE;
      draw();
    });
    box.replaceChildren(
      h("div", { class: "chips" }, ...chips),
      ...(subs.length ? subs.slice(0, limit).map((s) => row(s, show, draw)) : [h("p", { class: "muted" }, "Tady nic není.")]),
      subs.length > limit ? more : "",
    );
  };
  draw();
  return box;
}

function verdict(s: Recording): [string, string] {
  if (s.status === "failed") return ["bad", "chyba"];
  if (s.status !== "done") return ["", "vyhodnocuje se"];
  if (s.audio_only) return ["", "jen nahrávka"];
  if (s.mismatch) return ["", "nesedí noty"];
  if (s.measures_to_fix) return ["bad", `k opravě: ${s.measures_to_fix}`];
  if (s.measures_warn) return ["mid", `drobnosti: ${s.measures_warn}`];
  return ["good", "v pořádku"];
}

function row(s: Recording, show: { student?: boolean; title?: boolean }, redraw: () => void) {
  const [cls, text] = verdict(s);
  const when = formatDate(s.created_at);
  const title = [show.student && (s.student_name || "Bez jména"), show.title && s.title].filter(Boolean).join(" – ") || when;
  const facts = [title !== when && when, s.duration_s != null && formatDuration(s.duration_s), s.status === "failed" ? s.error : s.audio_only ? null : s.summary].filter(Boolean).join(" · ");
  const seen = h("button", { type: "button", class: "text-button" }, s.teacher_seen ? "Viděno ✓" : "Označit jako viděné");
  seen.addEventListener("click", async () => {
    seen.disabled = true;
    try {
      await api.viewed(s.teacher_token, s.id, !s.teacher_seen);
      s.teacher_seen = s.teacher_seen ? 0 : 1;
      redraw();
    } catch (e) {
      seen.disabled = false;
      alert((e as Error).message);
    }
  });
  return h(
    "div",
    { class: `item rec ${s.teacher_seen ? "seen" : "unseen"}` },
    h("div", {}, h("a", { href: `/ucitel/${encodeURIComponent(s.teacher_token)}/nahravka/${s.id}`, "data-link": true }, title), h("div", { class: "small muted" }, facts), seen),
    h("div", { class: "badges" }, s.starred ? h("span", { class: "badge star" }, "★ vybraná") : null, h("span", { class: `badge ${cls}` }, text), s.comment ? h("span", { class: "badge" }, "okomentováno") : null),
  );
}

/** Dokud se něco vyhodnocuje, stránka se sama obnovuje; ne pod rukama rozepsaného formuláře. */
export function refreshWhilePending(root: HTMLElement, subs: Recording[], reload: () => void) {
  if (!subs.some((s) => s.status === "queued" || s.status === "processing")) return;
  const shown = root.firstChild;
  const tick = () => {
    if (root.firstChild !== shown) return;
    if (root.querySelector("details[open]") || (root.contains(document.activeElement) && document.activeElement!.matches("input, select, textarea"))) setTimeout(tick, 3000);
    else reload();
  };
  setTimeout(tick, 3000);
}
