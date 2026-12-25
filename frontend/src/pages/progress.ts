import { formatDay, h, plural } from "../dom";
import type { Badge, Badges, SubmissionSummary } from "../types";

const ICONS: Record<string, string> = {
  streak: "M12 3c1 4 5 5.500 5 10a5 5 0 0 1-10 0c0-2 1-3 2-4 .5 1.500 1 2 2 2 .5-3-.5-5 1-8z",
  goals: "M5 12.500l4.500 4.500L19 7.500",
  improved: "M4 17l5-5 4 3 7-8M15 7h5v5",
  clean: "M12 4l2.300 5.200 5.700.6-4.300 3.800 1.200 5.600L12 16.300 7.100 19.200l1.200-5.600L4 9.800l5.700-.6z",
  plays: "M9 18V6l10-2v12M9 18a2.500 2.500 0 1 1-5 0 2.500 2.500 0 0 1 5 0zM19 16a2.500 2.500 0 1 1-5 0 2.500 2.500 0 0 1 5 0z",
  loyal: "M12 19S4.500 14.500 4.500 9.300A3.800 3.800 0 0 1 12 8a3.800 3.800 0 0 1 7.500 1.300C19.500 14.500 12 19 12 19z",
  pieces: "M12 7c-2-1.500-5-2-8-1.500v12c3-.5 6 0 8 1.500 2-1.500 5-2 8-1.500v-12c-3-.5-6 0-8 1.500zM12 7v12",
  minutes: "M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16zM12 8v4.500l3 2",
};

function tile(b: Badge) {
  const NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(NS, "path");
  path.setAttribute("d", ICONS[b.key]);
  svg.append(path);
  return h(
    "div",
    { class: `badge-tile l${b.level}` },
    h("div", { class: "medal" }, svg),
    h("div", {}, h("b", {}, b.name), h("div", { class: "small muted" }, b.what), h("div", { class: "small" }, b.next ? `${b.value} z ${b.next}` : `${b.value}, vše splněno`, b.level ? ` · stupeň ${b.level} ze ${b.levels}` : "")),
  );
}

export function badgesCard(b: Badges) {
  const got = b.items.filter((x) => x.level);
  const rest = b.items.filter((x) => !x.level);
  return h(
    "div",
    { class: "card" },
    h("h2", {}, "Odznaky"),
    b.streak > 1 ? h("p", {}, `Teď ${plural(b.streak, "den", "dny", "dní")} v řadě.`) : null,
    got.length ? h("div", { class: "badge-grid" }, ...got.map(tile)) : h("p", { class: "muted" }, "Zatím žádný. První přijde rychle."),
    rest.length ? h("details", { class: "fold" }, h("summary", {}, `Co jde ještě získat (${rest.length})`), h("div", { class: "badge-grid" }, ...rest.map(tile))) : null,
  );
}

/** Stupně, které přibyly od `before`. */
export function newBadges(before: Badges, after: Badges) {
  const old = new Map(before.items.map((b) => [b.key, b.level]));
  const fresh = after.items.filter((b) => b.level > (old.get(b.key) ?? 0));
  return fresh.length ? h("div", { class: "card new-badge", role: "status" }, h("h2", {}, fresh.length > 1 ? "Nové odznaky!" : "Nový odznak!"), h("div", { class: "badge-grid" }, ...fresh.map(tile))) : null;
}

/** Jak se skladba zlepšuje: podíl taktů bez opravy v jednotlivých nahrávkách. */
export function progressCard(subs: SubmissionSummary[]) {
  const runs = subs
    .filter((s) => s.status === "done" && !s.mismatch && s.measures_played)
    .sort((a, b) => a.created_at.localeCompare(b.created_at))
    .slice(-20)
    .map((s) => ({ at: s.created_at, bad: s.measures_to_fix ?? 0, played: s.measures_played!, whole: s.measures_played! >= 0.9 * (s.measures_total ?? 0), pct: Math.round(100 * (1 - (s.measures_to_fix ?? 0) / s.measures_played!)) }));
  if (runs.length < 2) return null;
  const first = runs[0];
  const last = runs[runs.length - 1];
  const read = h("p", { class: "small muted", "aria-live": "polite" }, "Ťukni na sloupec, ukáže se ta nahrávka.");
  const text = (r: (typeof runs)[number]) => `${formatDay(r.at)}: ${r.pct} % taktů bez opravy, k opravě ${r.bad} z ${r.played}${r.whole ? "" : " (jen část skladby)"}`;
  const width = `max-width:${Math.max(160, runs.length * 38)}px`; // popisek posledního dne patří pod poslední sloupec
  return h(
    "div",
    { class: "card" },
    h("h2", {}, "Jak se to zlepšuje"),
    h("p", {}, `Taktů bez opravy: poprvé ${first.pct} %, naposledy ${last.pct} %.`),
    h("div", { class: "runs", style: width }, ...runs.map((r) => h("button", { type: "button", title: text(r), "aria-label": text(r), onclick: () => (read.textContent = text(r)) }, h("i", { class: r.whole ? "" : "part", style: `height:${Math.max(3, r.pct)}%` })))),
    h("div", { class: "runs-axis small muted", style: width }, h("span", {}, formatDay(first.at)), h("span", {}, formatDay(last.at))),
    read,
  );
}
