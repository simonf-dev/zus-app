import { OpenSheetMusicDisplay } from "opensheetmusicdisplay";
import { h } from "./dom";
import { renderScore, segmentPlayer, STATUS_COLORS, type ScoreHandle } from "./score-view.js";
import type { AnalysisResult, MeasureResult } from "./types";

export function legend(): HTMLElement {
  const items: [string, string][] = [
    ["ok", "v pořádku"],
    ["warn", "drobnost"],
    ["error", "chyba"],
    ["extra", "nota navíc"],
    ["uncertain", "nejisté měření"],
  ];
  return h("div", { class: "legend" }, ...items.map(([k, label]) => h("span", {}, h("i", { style: `background:${STATUS_COLORS[k]}` }), label)));
}

/** Jen noty bez výsledku (před nahráním). */
export async function plainScore(container: HTMLElement, xml: string): Promise<ScoreHandle> {
  return renderScore(OpenSheetMusicDisplay, container, xml, null);
}

/** Obarvené noty + přehrávání taktů + seznam taktů k opravě. */
export async function resultView(root: HTMLElement, xml: string, result: AnalysisResult, audioUrl: string): Promise<() => void> {
  root.innerHTML = "";
  const s = result.summary;
  const headline = h("div", { class: `summary ${s.measures_to_fix ? "bad" : s.measures_warn ? "mid" : "good"}` }, capitalize(s.text));
  const meta = h(
    "div",
    { class: "muted small" },
    [result.tempo.text, Math.abs(result.tuning.offset_cents) >= 8 ? `housle jsou naladěné o ${Math.abs(result.tuning.offset_cents).toFixed(0)} centů ${result.tuning.offset_cents > 0 ? "výš" : "níž"} (do chyb se nepočítá)` : null]
      .filter(Boolean)
      .join(" · "),
  );
  const scoreBox = h("div", { class: "score" });
  const hint = h("div", { class: "hint muted small" }, "Klikněte na takt a přehraje se ten úsek nahrávky.");
  const audio = h("audio", { controls: true, preload: "auto", src: audioUrl, class: "player" });
  const player = segmentPlayer(audio);
  const list = h("div", { class: "measure-list" });
  root.append(headline, meta, legend(), scoreBox, hint, audio, list);

  let handle: ScoreHandle | null = null;
  const play = (m: MeasureResult) => {
    handle?.setActive(m.measure_idx);
    hint.textContent = `Takt ${m.measure}: ${m.issues.length ? m.issues.join(", ") : "v pořádku"}`;
    player.play(m.start_ms, m.end_ms);
  };
  handle = await renderScore(OpenSheetMusicDisplay, scoreBox, xml, result, { onMeasureClick: play });

  const bad = result.measures.filter((m) => m.status === "error" || m.status === "warn");
  if (bad.length) {
    list.append(h("h3", {}, "Takty k procvičení"));
    for (const m of bad) {
      list.append(
        h(
          "button",
          { class: `measure-item st-${m.status}`, type: "button", onclick: () => play(m) },
          h("b", {}, `Takt ${m.measure}`),
          " ",
          m.issues.join(", ") || (m.status === "warn" ? "pozor" : "chyba"),
          h("span", { class: "play" }, "▶"),
        ),
      );
    }
  }
  return () => handle?.destroy();
}

function capitalize(s: string) {
  return s ? s[0].toUpperCase() + s.slice(1) : s;
}
