"""HTML report pro CLI: noty obarvené po taktech + přehrání úseků + tabulka not."""

from __future__ import annotations

import html
import json
import os
import re

OSMD_CDN = "https://cdn.jsdelivr.net/npm/opensheetmusicdisplay@1.9.9/build/opensheetmusicdisplay.min.js"
_SCORE_VIEW = os.path.join(os.path.dirname(__file__), "..", "..", "frontend", "src", "score-view.js")


def _score_view_js() -> str:
    src = open(_SCORE_VIEW, encoding="utf-8").read()
    return re.sub(r"^export\s+", "", src, flags=re.M)


def _json_script(obj) -> str:
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


def write_report(out_path: str, musicxml_path: str, audio_path: str, result: dict) -> None:
    xml = open(musicxml_path, encoding="utf-8", errors="replace").read()
    audio_rel = os.path.relpath(os.path.abspath(audio_path), os.path.dirname(os.path.abspath(out_path)))
    title = result.get("score_title") or os.path.basename(musicxml_path)
    rows = []
    for n in result["notes"]:
        if n["kind"] == "extra":
            rows.append(f"<tr class='st-extra'><td>{n['measure']}</td><td>{n['note_index']}+</td><td>+{html.escape(n['played_pitch'])}</td><td></td><td>{n['onset_ms']}</td><td></td><td>navíc</td><td>{n['confidence']:.2f}</td></tr>")
            continue
        cents = "" if n["cents"] is None else f"{n['cents']:+.0f}"
        onset = "" if n["onset_ms"] is None else n["onset_ms"]
        dev = "" if n["onset_dev_ms"] is None else f"{n['onset_dev_ms']:+d}"
        rows.append(
            f"<tr class='st-{n['status']}'><td>{n['measure']}</td><td>{n['note_index']}</td><td>{html.escape(n['expected_pitch'])}</td>"
            f"<td>{cents}</td><td>{onset}</td><td>{dev}</td><td>{n['status']} <small>({n['pitch_status']}/{n['rhythm_status']})</small></td><td>{n['confidence']:.2f}</td></tr>"
        )
    page = f"""<!doctype html>
<html lang="cs"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)} – analýza</title>
<style>
:root {{ color-scheme: light; --fg:#1b1b1b; --muted:#666; --bg:#fafafa; }}
body {{ font: 15px/1.45 system-ui, sans-serif; margin: 0; background: var(--bg); color: var(--fg); }}
main {{ max-width: 1100px; margin: 0 auto; padding: 16px; }}
.summary {{ font-size: 18px; margin: 8px 0 4px; }}
.meta {{ color: var(--muted); font-size: 13px; }}
#score {{ background: #fff; border: 1px solid #ddd; border-radius: 8px; margin: 12px 0; min-height: 200px; overflow-x: auto; }}
table {{ border-collapse: collapse; width: 100%; font-size: 13px; background:#fff; }}
td, th {{ padding: 3px 6px; border-bottom: 1px solid #eee; text-align: left; }}
.st-ok td:nth-child(7) {{ color: #1f9d55; }} .st-warn td:nth-child(7) {{ color: #e07b00; }}
.st-error td:nth-child(7), .st-missing td:nth-child(7) {{ color: #d62828; font-weight: 600; }}
.st-extra td {{ color: #8e24aa; }} .st-uncertain td:nth-child(7) {{ color: #888; }}
.legend span {{ display:inline-block; margin-right: 12px; }} .legend i {{ display:inline-block; width:10px; height:10px; border-radius:50%; margin-right:4px; }}
audio {{ width: 100%; }}
</style></head><body><main>
<h1 style="font-size:20px;margin:0">{html.escape(title)}</h1>
<div class="summary">{html.escape(result['summary']['text'])}</div>
<div class="meta">{html.escape(result['tempo'].get('text') or '')} · ladění nástroje {result['tuning']['offset_cents']:+.0f} c · detektor {html.escape(result['pitch_backend'])} · analýza {result['timings_s']['total']:.1f} s</div>
<div class="legend meta" style="margin-top:6px">
<span><i style="background:#1f9d55"></i>v pořádku</span><span><i style="background:#e07b00"></i>pozor</span><span><i style="background:#d62828"></i>chyba / vynechaná</span><span><i style="background:#8e24aa"></i>navíc</span><span><i style="background:#9aa0a6"></i>nejisté</span>
</div>
<div id="score"></div>
<p class="meta" id="hint">Klikněte na takt pro přehrání úseku nahrávky.</p>
<audio id="audio" controls preload="auto" src="{html.escape(audio_rel)}"></audio>
<h2 style="font-size:16px">Noty</h2>
<table><thead><tr><th>takt</th><th>#</th><th>nota</th><th>centy</th><th>nástup ms</th><th>odch. ms</th><th>stav</th><th>jistota</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table>
</main>
<script src="{OSMD_CDN}"></script>
<script type="application/json" id="xml">{_json_script(xml)}</script>
<script type="application/json" id="result">{_json_script(result)}</script>
<script>
{_score_view_js()}
const xml = JSON.parse(document.getElementById('xml').textContent);
const result = JSON.parse(document.getElementById('result').textContent);
const player = segmentPlayer(document.getElementById('audio'));
renderScore(opensheetmusicdisplay.OpenSheetMusicDisplay, document.getElementById('score'), xml, result, {{
  onMeasureClick: (m) => {{
    document.getElementById('hint').textContent = 'Takt ' + m.measure + ': ' + (m.issues.join(', ') || 'v pořádku');
    player.play(m.start_ms, m.end_ms);
  }}
}}).catch(e => {{ document.getElementById('score').textContent = 'Chyba zobrazení not: ' + e; console.error(e); }});
</script>
</body></html>
"""
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(page)
