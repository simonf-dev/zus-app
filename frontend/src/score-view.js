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

/** Značky u not: co přesně bylo špatně. */
export const MARKS = {
  high: ["↑", "vysoko"],
  low: ["↓", "nízko"],
  early: ["←", "brzy"],
  late: ["→", "pozdě"],
  wrong: ["✕", "jiný tón"],
  missing: ["○", "chybí"],
  graze: ["~", "cizí tón, sjezd nebo mezera"],
  slide: ["~", ""],
  gap: ["~", ""],
};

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
 * @param {{onSelect?: (m: object, note: object|null) => void, onMeasureClick?: (m: object) => void, zoom?: number}} opts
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
      const color = STATUS_COLORS[n.status] || STATUS_COLORS.uncertain;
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
  }

  let active = null;
  let selected = null; // vybraná nota
  let spots = []; // kde jsou noty na obrazovce
  let userZoom = null;
  const zoomFor = () => userZoom ?? opts.zoom ?? (container.clientWidth < 600 ? 0.62 : container.clientWidth < 900 ? 0.8 : 1.0);

  function draw() {
    osmd.zoom = zoomFor();
    osmd.render();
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
    const extrasBy = new Map();
    for (const n of result.notes) if (n.kind === "extra") extrasBy.set(n.measure_idx, (extrasBy.get(n.measure_idx) || 0) + 1);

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
      box.title = `Takt ${m.measure}: ${STATUS_LABELS[m.status] || m.status}${m.issues && m.issues.length ? " – " + m.issues.join(", ") : ""}`;
      box.setAttribute("aria-label", box.title);
      box.style.cssText = `position:absolute;left:${x}px;top:${y}px;width:${w}px;height:${h}px;` +
        `background:${MEASURE_FILL[m.status] || "transparent"};border:0;border-radius:4px;pointer-events:auto;cursor:pointer;padding:0;`;
      if (extrasBy.get(mi)) {
        const tag = document.createElement("span");
        tag.textContent = "+" + extrasBy.get(mi);
        tag.title = "nota navíc";
        tag.style.cssText = `position:absolute;right:2px;top:0;font:600 ${Math.max(10, 1.2 * unit)}px system-ui;color:${STATUS_COLORS.extra};`;
        box.appendChild(tag);
      }
      box.addEventListener("click", (e) => {
        // z klávesnice (bez souřadnic) se vybere první nota s chybou, jinak první v taktu
        const px = e.clientX - container.getBoundingClientRect().left;
        const inMeasure = spots.filter((s) => s.x >= x - 2 && s.x <= x + w + 2 && s.bottom > y - 4 * unit && s.top < y + h + 4 * unit);
        const near = e.detail ? inMeasure.sort((a, b) => Math.abs(a.x - px) - Math.abs(b.x - px))[0] : inMeasure.find((s) => s.n.status !== "ok") || inMeasure[0];
        select(m, near ? near.n : null);
        opts.onSelect && opts.onSelect(m, near ? near.n : null);
        opts.onMeasureClick && opts.onMeasureClick(m);
      });
      overlay.appendChild(box);
      // značky pod osnovou, u hlubokých not pod notou
      for (const s of spots) {
        if (!s.first || s.n.measure_idx !== mi) continue;
        const ds = marksOf.get(`${mi}:${s.n.note_index}`);
        if (!ds) continue;
        const size = Math.max(11, 1.5 * unit);
        const top = Math.max(y + 5.6 * unit, s.bottom + 1);
        const el = document.createElement("span");
        el.className = "sv-mark";
        el.setAttribute("aria-hidden", "true");
        el.style.cssText = `position:absolute;left:${s.x - size}px;top:${top}px;width:${2 * size}px;text-align:center;font:700 ${size}px/1 system-ui;`;
        for (const sym of new Set(ds.map((d) => MARKS[d.kind][0]))) {
          const worst = ds.filter((d) => MARKS[d.kind][0] === sym).some((d) => d.severity === "error") ? "error" : ds.find((d) => MARKS[d.kind][0] === sym).severity;
          const part = document.createElement("span");
          part.textContent = sym;
          part.style.color = worst === "info" ? "#5E5A53" : STATUS_COLORS[worst];
          el.appendChild(part);
        }
        overlay.appendChild(el);
      }
    });
    ring();
    if (active !== null) setActive(active);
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
    setActive(m.measure_idx);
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
    if (Math.abs(container.clientWidth - lastW) < 8) return;
    lastW = container.clientWidth;
    clearTimeout(t);
    t = setTimeout(draw, 200);
  };
  window.addEventListener("resize", onResize);
  return {
    osmd,
    setActive,
    select,
    setZoom(z) {
      userZoom = z;
      lastW = container.clientWidth;
      draw();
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
