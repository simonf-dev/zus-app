"""E2E test nahrávání: headless Chrome s falešným mikrofonem (WAV) projde stránku žáka.

    python tools/e2e_record.py http://localhost:8765/zak/<token> mic.wav out.png [--play 28]

Spustí Chrome s --use-file-for-fake-audio-capture, klikne „Nahrát“, počká, klikne
„Hotovo“, počká na výsledek a uloží snímek obrazovky.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

import websockets


async def main(url: str, wav: str, png: str, play_s: float) -> int:
    port = 9333
    prof = tempfile.mkdtemp(dir=os.environ.get("ZUS_TMP", None))
    chrome = subprocess.Popen(
        [
            "google-chrome", "--headless=new", "--no-sandbox", "--disable-gpu", f"--user-data-dir={prof}",
            f"--remote-debugging-port={port}", "--window-size=500,1600", "--autoplay-policy=no-user-gesture-required",
            "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream", f"--use-file-for-fake-audio-capture={wav}",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(50):
            try:
                tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json"))
                break
            except Exception:
                time.sleep(0.2)
        ws_url = next(t["webSocketDebuggerUrl"] for t in tabs if t["type"] == "page")
        async with websockets.connect(ws_url, max_size=50_000_000) as ws:
            mid = 0

            async def cmd(method, **params):
                nonlocal mid
                mid += 1
                await ws.send(json.dumps({"id": mid, "method": method, "params": params}))
                while True:
                    msg = json.loads(await ws.recv())
                    if msg.get("id") == mid:
                        if "error" in msg:
                            raise RuntimeError(msg["error"])
                        return msg.get("result", {})

            async def js(expr):
                r = await cmd("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
                return r.get("result", {}).get("value")

            await cmd("Page.enable")
            await cmd("Runtime.enable")
            await cmd("Page.navigate", url=url)
            await asyncio.sleep(1)
            # výchozí žák, zadání z url musí být jeho
            await js("fetch('/api/login', {method: 'POST', body: new URLSearchParams({username: 'zak', password: 'zus'})})")
            await cmd("Page.navigate", url=url)
            for _ in range(100):
                if await js("!!document.querySelector('button.big') && !!document.querySelector('.score svg')"):
                    break
                await asyncio.sleep(0.2)
            print("stránka načtena")
            await js("document.querySelector('button.big').click()")
            t0 = time.time()
            await asyncio.sleep(play_s)
            print("stav:", await js("document.querySelector('.rec-status').textContent"))
            await js("document.querySelector('button.big').click()")
            for _ in range(240):
                done = await js("!!document.querySelector('.result .summary') || !!document.querySelector('.result .error')")
                if done:
                    break
                await asyncio.sleep(0.5)
            print(f"výsledek po {time.time() - t0:.0f} s:", await js("(document.querySelector('.result .summary')||document.querySelector('.result .error')||{}).textContent"))
            await asyncio.sleep(1.5)
            shot = await cmd("Page.captureScreenshot", format="png", captureBeyondViewport=True)
            open(png, "wb").write(base64.b64decode(shot["data"]))
            ok = await js("!!document.querySelector('.result .summary')")
            return 0 if ok else 1
    finally:
        chrome.terminate()


if __name__ == "__main__":
    args = sys.argv[1:]
    play = 28.0
    if "--play" in args:
        i = args.index("--play")
        play = float(args[i + 1])
        del args[i : i + 2]
    sys.exit(asyncio.run(main(args[0], args[1], args[2], play)))
