// Zobrazení not s obarvením podle výsledku analýzy.
// Sdílené mezi webovou appkou (import) a HTML reportem z CLI (vloží se inline).
// Závisí jen na třídě OpenSheetMusicDisplay, kterou dostane jako parametr.

export const STATUS_COLORS = {
  ok: "#2E7D4F",
  warn: "#C77700",
  error: "#B3261E",
  missing: "#B3261E",
  extra: "#6A3D8F",
  uncertain: "#A8A39A",
  unplayed: "#CFC9BE",
  na: "#A8A39A",
};

export const STATUS_LABELS = {
  ok: "v pořádku",
  warn: "pozor",
  error: "chyba",
  missing: "vynechaná",
  extra: "navíc",
  uncertain: "nejisté",
  unplayed: "nezahráno",
};

const MEASURE_FILL = {
  ok: "rgba(31,157,85,0.10)",
  warn: "rgba(224,123,0,0.16)",
  error: "rgba(214,40,40,0.16)",
  uncertain: "rgba(154,160,166,0.16)",
};

/** Značky u not. Tvar říká druh: kolečko = výška, čtverec = rytmus, štítek = jiný tón. */
export const MARKS = {
  high: "moc vysoko",
  low: "moc nízko",
  long: "moc dlouhá",
  short: "moc krátká",
  early: "krátká pomlka před ní",
  late: "dlouhá pomlka před ní",
  wrong: "jiný tón (který zazněl)",
  missing: "vynechaná nota",
  extra: "tón navíc",
  graze: "zavadění o jiný tón",
  slide: "slyšitelný sjezd",
  gap: "mezera mezi tóny",
  fixed: "opraveno",
};
const GLYPHS = {
  high: "M10 15V5.5M5.800 9.500 10 5.300l4.200 4.200",
  low: "M10 5v9.500M5.800 10.500 10 14.700l4.200-4.200",
  long: "M4.500 10h11M7.300 7 4.300 10l3 3M12.700 7l3 3-3 3",
  short: "M3.500 10h4.700M6 7.200 8.700 10 6 12.800M16.500 10h-4.700M14 7.200 11.300 10l2.700 2.800",
  early: "M9.700 5.800 5.500 10l4.200 4.200M14.700 5.800 10.500 10l4.200 4.200",
  late: "M10.300 5.800 14.500 10l-4.200 4.200M5.300 5.800 9.500 10l-4.200 4.200",
  missing: "M6.500 10h7",
  extra: "M10 5.500v9M5.500 10h9",
  graze: "M4.800 11c1.700-4 3.500-4 5.200-1s3.500 3 5.200-1",
  slide: "M5.500 14 14.500 6",
  gap: "M6.500 5.500v9M13.500 5.500v9",
  fixed: "M5.500 10.500 8.800 13.800 14.700 7",
};

/** SVG značky; `played` = jméno zahraného tónu do štítku. */
export function markSvg(kind, severity, size = 20, played = "") {
  const info = severity === "info";
  const color = kind === "fixed" ? STATUS_COLORS.ok : kind === "extra" ? STATUS_COLORS.extra : info ? "#5E5A53" : STATUS_COLORS[severity] || STATUS_COLORS.error;
  const name = (kind === "wrong" && (played || "?")) || (kind === "extra" && played && "+" + played);
  if (name) {
    const w = 9 + 7.5 * name.length;
    return `<svg aria-hidden="true" width="${(size * w) / 20}" height="${size}" viewBox="0 0 ${w} 20"><rect x="0.500" y="1" width="${w - 1}" height="18" rx="5" fill="${color}"/><text x="${w / 2}" y="14.500" text-anchor="middle" font-family="Inter,system-ui,sans-serif" font-size="13" font-weight="700" fill="#fff">${name}</text></svg>`;
  }
  const hollow = info || kind === "missing";
  const shape = ["long", "short", "early", "late"].includes(kind) || (kind === "gap" && !info) ? `<rect x="1" y="1" width="18" height="18" rx="4"` : `<circle cx="10" cy="10" r="9"`;
  return `<svg aria-hidden="true" width="${size}" height="${size}" viewBox="0 0 20 20">${shape} fill="${hollow ? "#fff" : color}" stroke="${color}" stroke-width="1.600"${kind === "missing" ? ' stroke-dasharray="3.500 2.500"' : ""}/><path d="${GLYPHS[kind]}" fill="none" stroke="${hollow ? color : "#fff"}" stroke-width="2.200" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
}

const MIN_FIT = 0.4; // menší noty by nešly přečíst
const MAX_FIT = 2.2;
const fitCache = new Map();

/** Noty jednoho taktu v pořadí, v jakém je počítá analýza (bez pomlk a ozdob, akord = 1). */
function measureNotes(sourceMeasure) {
  const out = [];
  for (const container of sourceMeasure.VerticalSourceStaffEntryContainers) {
    const se = container.StaffEntries[0];
    if (!se) continue;
    for (const ve of se.VoiceEntries) {
      if (ve.IsGrace) continue;
      const pitched = ve.Notes.filter((n) => !n.isRest());
      if (pitched.length) out.push({ voiceEntry: ve, notes: pitched });
    }
  }
  return out;
}

function colorEntry(entry, color) {
  for (const n of entry.notes) n.NoteheadColor = color;
  try {
    entry.voiceEntry.StemColor = color;
  } catch (_) {
    /* starší OSMD */
  }
}

/**
 * Vykreslí noty a obarví je.
 * @param {any} OSMD třída OpenSheetMusicDisplay
 * @param {HTMLElement} container
 * @param {string} xml MusicXML
 * @param {object|null} result výsledek analýzy (JSON z backendu) nebo null
 * @param {object} opts
 *   onSelect(takt, nota|null), onMeasureClick(takt), zoom,
 *   describe(nota, takt) -> řádky do bubliny nad notou,
 *   practice: příprava na další hraní – barevné jsou jen chyby, zbytek jsou čisté noty,
 *   fixed: množina "takt:nota", které jsou oproti minule opravené
 */
export async function renderScore(OSMD, container, xml, result, opts = {}) {
  container.innerHTML = "";
  container.style.position = "relative";
  const host = document.createElement("div");
  const overlay = document.createElement("div");
  overlay.style.cssText = "position:absolute;inset:0;pointer-events:none;";
  container.append(host, overlay);

  const osmd = new OSMD(host, {
    autoResize: false,
    backend: "svg",
    drawTitle: true,
    drawComposer: false,
    drawCredits: false,
    drawPartNames: false,
    drawMeasureNumbers: true,
    measureNumberInterval: 1,
    coloringEnabled: true,
    defaultColorNotehead: "#1C1B19",
    defaultColorStem: "#1C1B19",
  });
  await osmd.load(xml);

  const measuresByIdx = new Map();
  const entryOfNote = []; // [{n, entry}] pro ťuknutí a značky
  const marksOf = new Map(); // "takt:nota" -> [{kind, severity}]
  if (result) {
    for (const m of result.measures) measuresByIdx.set(m.measure_idx, m);
    const src = osmd.Sheet.SourceMeasures;
    const cache = new Map();
    const entriesOf = (mi) => {
      if (!cache.has(mi)) cache.set(mi, src[mi] ? measureNotes(src[mi]) : []);
      return cache.get(mi);
    };
    for (const n of result.notes) {
      if (n.kind !== "note") continue;
      const bad = ["warn", "error", "missing"].includes(n.status);
      const color = opts.practice && !bad ? "#1C1B19" : STATUS_COLORS[n.status] || STATUS_COLORS.uncertain;
      const targets = [[n.measure_idx, n.note_index], ...(n.tied || [])];
      for (const [mi, ni] of targets) {
        const e = entriesOf(mi)[ni];
        if (!e) continue;
        colorEntry(e, color);
        entryOfNote.push({ n, entry: e, first: mi === n.measure_idx && ni === n.note_index });
      }
    }
  }

  if (result) {
    for (const d of [...result.measures.flatMap((m) => m.details || []), ...(result.clean || [])]) {
      if (d.note_index === null || !MARKS[d.kind]) continue;
      const k = `${d.measure_idx}:${d.note_index}`;
      marksOf.set(k, [...(marksOf.get(k) || []), d]);
    }
    for (const k of opts.fixed || []) if (!marksOf.has(k)) marksOf.set(k, [{ kind: "fixed", severity: "ok" }]);
    for (const n of result.notes) {
      if (n.kind !== "extra") continue;
      const k = `${n.measure_idx}:${n.note_index}`;
      const d = (measuresByIdx.get(n.measure_idx)?.details || []).find((x) => x.kind === "extra" && x.end_ms >= n.end_ms && x.start_ms <= n.onset_ms);
      marksOf.set(k, [...(marksOf.get(k) || []), { kind: "extra", severity: "error", played: d?.played }]);
    }
  }

  let active = null;
  let selected = null; // vybraná nota
  let spots = []; // kde jsou noty na obrazovce
  let userZoom = null;
  let compactMode = false; // přes celou obrazovku: bez názvu a s úzkými okraji
  const zoomFor = () => userZoom ?? opts.zoom ?? (container.clientWidth < 600 ? 0.75 : container.clientWidth < 900 ? 0.8 : 1.0);

  // „všechno na obrazovku“: funkce, která vrací volnou výšku v px, nebo null
  let room = null;
  const rules = osmd.EngravingRules;
  const roomy = { RenderTitle: rules.RenderTitle, PageTopMargin: rules.PageTopMargin, PageBottomMargin: rules.PageBottomMargin, PageLeftMargin: rules.PageLeftMargin, PageRightMargin: rules.PageRightMargin };
  const compact = { RenderTitle: false, PageTopMargin: 3, PageBottomMargin: 4, PageLeftMargin: 2, PageRightMargin: 2 };

  const heightAt = (z) => {
    osmd.zoom = z;
    osmd.render();
    return host.offsetHeight;
  };

  /** Největší noty, které se vejdou do volné výšky celé (nejmíň MIN_FIT, pak se posouvá). */
  function fit() {
    const avail = room();
    const key = `${xml.length}:${container.clientWidth}:${avail}`;
    if (fitCache.has(key)) return heightAt(fitCache.get(key));
    let lo = 0;
    let hi = Infinity;
    let z = Math.min(MAX_FIT, Math.max(MIN_FIT, osmd.zoom || 1));
    for (let i = 0; i < 7; i++) {
      const height = heightAt(z);
      if (height <= avail) lo = Math.max(lo, z);
      else hi = Math.min(hi, z);
      if ((lo === z && (height > 0.93 * avail || z >= MAX_FIT)) || (height > avail && z <= MIN_FIT)) break;
      // plocha not roste s druhou mocninou zvětšení; pak už jen půlení
      let next = z * Math.sqrt(avail / height) * 0.985;
      if (next <= lo || next >= hi) next = (lo + Math.min(hi, MAX_FIT)) / 2;
      next = Math.min(MAX_FIT, Math.max(MIN_FIT, next));
      if (Math.abs(next - z) < 0.01) break;
      z = next;
    }
    const best = lo || MIN_FIT;
    if (osmd.zoom !== best) heightAt(best);
    fitCache.set(key, best);
  }

  function draw() {
    Object.assign(rules, compactMode ? compact : roomy);
    if (room) fit();
    else heightAt(zoomFor());
    overlay.innerHTML = "";
    if (!result) return;
    const svg = host.querySelector("svg");
    if (!svg) return;
    const cr = container.getBoundingClientRect();
    const sr = svg.getBoundingClientRect();
    const ox = sr.left - cr.left;
    const oy = sr.top - cr.top;
    const unit = 10 * osmd.zoom;
    spots = [];
    for (const { n, entry, first } of entryOfNote) {
      const g = osmd.EngravingRules.GNote(entry.notes[0]);
      const el = g && g.getSVGGElement && g.getSVGGElement();
      if (!el) continue;
      const r = el.getBoundingClientRect();
      spots.push({ n, first, x: r.left - cr.left + r.width / 2, top: r.top - cr.top, bottom: r.bottom - cr.top });
    }
    const placed = []; // už umístěné značky, další se jim vyhnou

    osmd.GraphicSheet.MeasureList.forEach((staves, mi) => {
      const gm = staves && staves[0];
      const m = measuresByIdx.get(mi);
      if (!gm || !m) return;
      const ps = gm.PositionAndShape;
      const x = ox + ps.AbsolutePosition.x * unit;
      const y = oy + (ps.AbsolutePosition.y - 1.5) * unit;
      const w = ps.Size.width * unit;
      const h = 7 * unit;
      const box = document.createElement("button");
      box.type = "button";
      box.className = "sv-measure";
      box.dataset.measureIdx = String(mi);
      box.setAttribute("aria-label", `Takt ${m.measure}: ${STATUS_LABELS[m.status] || m.status}${m.issues && m.issues.length ? " – " + m.issues.join(", ") : ""}`);
      box.style.cssText = `position:absolute;left:${x}px;top:${y}px;width:${w}px;height:${h}px;` +
        `background:${(!opts.practice && MEASURE_FILL[m.status]) || "transparent"};border:0;border-radius:4px;pointer-events:auto;cursor:pointer;padding:0;`;
      const inMeasure = spots.filter((s) => s.x >= x - 2 && s.x <= x + w + 2 && s.bottom > y - 4 * unit && s.top < y + h + 4 * unit);
      const nearest = (e) => {
        const px = e.clientX - container.getBoundingClientRect().left;
        return [...inMeasure].sort((a, b) => Math.abs(a.x - px) - Math.abs(b.x - px))[0];
      };
      box.addEventListener("click", (e) => {
        // z klávesnice (bez souřadnic) se vybere první nota s chybou, jinak první v taktu
        const near = e.detail ? nearest(e) : inMeasure.find((s) => s.n.status !== "ok") || inMeasure[0];
        select(m, near ? near.n : null);
        opts.onSelect && opts.onSelect(m, near ? near.n : null);
        opts.onMeasureClick && opts.onMeasureClick(m);
      });
      // myší stačí najet na notu
      box.addEventListener("pointermove", (e) => e.pointerType === "mouse" && tip(nearest(e), m));
      box.addEventListener("pointerleave", () => tip(null));
      overlay.appendChild(box);
      // značky pod osnovou, u hlubokých not pod notou
      const size = Math.max(14, 1.8 * unit);
      for (const s of inMeasure) {
        if (!s.first || s.n.measure_idx !== mi) continue;
        for (const d of marksOf.get(`${mi}:${s.n.note_index}`) || []) {
          const el = document.createElement("span");
          el.className = "sv-mark";
          el.innerHTML = markSvg(d.kind, d.severity, size, d.played);
          const mw = Number(el.firstChild.getAttribute("width"));
          const r = { l: s.x - mw / 2 + (d.kind === "extra" ? size : 0), t: Math.max(y + 5.7 * unit, s.bottom + 2) };
          while (placed.some((p) => r.l < p.l + p.w && p.l < r.l + mw && r.t < p.t + size && p.t < r.t + size)) r.t += size + 1;
          placed.push({ ...r, w: mw });
          el.style.cssText = `position:absolute;left:${r.l}px;top:${r.t}px;line-height:0;`;
          overlay.appendChild(el);
        }
      }
    });
    tip(null);
    ring();
    if (active !== null) setActive(active);
  }

  /** Bublina nad notou, na které je myš. */
  let bubble = null;
  function tip(spot, m) {
    if (bubble && spot && bubble.n === spot.n) return;
    if (bubble) bubble.el.remove();
    bubble = null;
    const lines = spot && opts.describe ? opts.describe(spot.n, m) : [];
    if (!lines.length) return;
    const el = document.createElement("div");
    el.className = "sv-tip";
    el.append(...lines.map((t) => Object.assign(document.createElement("div"), { textContent: t })));
    overlay.appendChild(el);
    const w = el.offsetWidth;
    el.style.left = `${Math.max(4, Math.min(container.clientWidth - w - 4, spot.x - w / 2))}px`;
    el.style.top = `${Math.max(2, spot.top - el.offsetHeight - 8)}px`;
    bubble = { n: spot.n, el };
  }

  /** Kroužek kolem vybrané noty. */
  function ring() {
    overlay.querySelectorAll(".sv-ring").forEach((el) => el.remove());
    for (const s of spots) {
      if (s.n !== selected) continue;
      const el = document.createElement("span");
      el.className = "sv-ring";
      el.style.cssText = `position:absolute;left:${s.x - 10}px;top:${s.top - 4}px;width:20px;height:${s.bottom - s.top + 8}px;border:2px solid #8B4A1C;border-radius:10px;`;
      overlay.appendChild(el);
    }
  }

  function select(m, n) {
    selected = n;
    setActive(n ? null : m.measure_idx); // vybraná je nota, ne celý takt
    ring();
  }

  function setActive(mi) {
    active = mi;
    for (const el of overlay.querySelectorAll(".sv-measure")) {
      el.style.outline = el.dataset.measureIdx === String(mi) ? "2px solid #8B4A1C" : "none";
    }
  }

  draw();
  let t = null;
  let lastW = container.clientWidth;
  const onResize = () => {
    if (compactMode || Math.abs(container.clientWidth - lastW) < 8) return; // celou obrazovku hlídá ten, kdo ji otevřel
    lastW = container.clientWidth;
    clearTimeout(t);
    t = setTimeout(draw, 200);
  };
  window.addEventListener("resize", onResize);
  return {
    osmd,
    setActive,
    select,
    /** Zvětšení, null = podle šířky. */
    setZoom(z) {
      userZoom = z;
      room = null;
      lastW = container.clientWidth;
      draw();
    },
    /** Celé noty do volné výšky. */
    fit(getHeight) {
      room = getHeight;
      draw();
    },
    zoom: () => osmd.zoom,
    setCompact(on) {
      compactMode = on;
    },
    /** Kde na výšku začíná takt (px od začátku not). */
    measureTop(i) {
      const gm = osmd.GraphicSheet.MeasureList[Math.min(i, osmd.GraphicSheet.MeasureList.length - 1)]?.[0];
      return gm ? gm.PositionAndShape.AbsolutePosition.y * 10 * osmd.zoom : 0;
    },
    destroy() {
      window.removeEventListener("resize", onResize);
      container.innerHTML = "";
    },
  };
}

/** Přehrávač úseků nahrávky: přehraje [start_ms, end_ms] a zastaví. */
export function segmentPlayer(audioEl) {
  let stopAt = null;
  audioEl.addEventListener("timeupdate", () => {
    if (stopAt !== null && audioEl.currentTime >= stopAt) {
      audioEl.pause();
      stopAt = null;
    }
  });
  return {
    play(startMs, endMs) {
      const pad = 0.15;
      audioEl.currentTime = Math.max(0, startMs / 1000 - pad);
      stopAt = endMs / 1000 + pad;
      audioEl.play();
    },
    stop() {
      stopAt = null;
      audioEl.pause();
    },
  };
}
