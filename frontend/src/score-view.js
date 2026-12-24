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
 * @param {{onMeasureClick?: (m: object) => void, zoom?: number}} opts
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
        if (e) colorEntry(e, color);
      }
    }
  }

  let active = null;
  const zoomFor = () => opts.zoom ?? (container.clientWidth < 600 ? 0.62 : container.clientWidth < 900 ? 0.8 : 1.0);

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
      box.addEventListener("click", () => {
        setActive(mi);
        opts.onMeasureClick && opts.onMeasureClick(m);
      });
      overlay.appendChild(box);
    });
    if (active !== null) setActive(active);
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
