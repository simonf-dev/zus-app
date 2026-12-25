// Nahrávání v prohlížeči: ladička A, odpočet s metronomem, MediaRecorder.

let ctx: AudioContext | null = null;
function audioCtx(): AudioContext {
  if (!ctx) ctx = new (window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext)();
  if (ctx.state === "suspended") void ctx.resume();
  return ctx;
}

/** Ladička: tón A (440 Hz) se svrchními tóny, ať je na mobilním reproduktoru slyšet. */
export class TuningFork {
  private nodes: { osc: OscillatorNode[]; gain: GainNode } | null = null;
  get playing() {
    return this.nodes !== null;
  }
  start(freq = 440) {
    if (this.nodes) return;
    const c = audioCtx();
    const gain = c.createGain();
    gain.gain.setValueAtTime(0, c.currentTime);
    gain.gain.linearRampToValueAtTime(0.25, c.currentTime + 0.05);
    gain.connect(c.destination);
    const osc = [1, 2, 3].map((k) => {
      const o = c.createOscillator();
      const g = c.createGain();
      g.gain.value = 1 / (k * k);
      o.frequency.value = freq * k;
      o.connect(g).connect(gain);
      o.start();
      return o;
    });
    this.nodes = { osc, gain };
  }
  stop() {
    if (!this.nodes) return;
    const c = audioCtx();
    const { osc, gain } = this.nodes;
    gain.gain.linearRampToValueAtTime(0, c.currentTime + 0.05);
    osc.forEach((o) => o.stop(c.currentTime + 0.06));
    this.nodes = null;
  }
}

function click(out: AudioNode, at: number, accent: boolean) {
  const c = audioCtx();
  const o = c.createOscillator();
  const g = c.createGain();
  o.frequency.value = accent ? 1600 : 1000;
  g.gain.setValueAtTime(0.0001, at);
  g.gain.exponentialRampToValueAtTime(0.5, at + 0.002);
  g.gain.exponentialRampToValueAtTime(0.0001, at + 0.05);
  o.connect(g).connect(out);
  o.start(at);
  o.stop(at + 0.06);
}

/** Odpočet jednoho taktu v tempu úkolu. Volá onBeat(zbývá) na každou dobu. Vrátí čas další doby, zrušený null. */
export function countIn(beats: number, bpm: number, onBeat: (left: number) => void, signal: AbortSignal): Promise<number | null> {
  const c = audioCtx();
  const spb = 60 / bpm;
  const t0 = c.currentTime + 0.15;
  const n = Math.max(2, Math.min(8, Math.round(beats)));
  const out = c.createGain();
  out.connect(c.destination);
  for (let i = 0; i < n; i++) click(out, t0 + i * spb, i === 0);
  return new Promise((resolve) => {
    const timers = Array.from({ length: n }, (_, i) => setTimeout(() => onBeat(n - i), (0.15 + i * spb) * 1000));
    timers.push(setTimeout(() => resolve(t0 + n * spb), (0.15 + n * spb) * 1000));
    signal.addEventListener("abort", () => {
      timers.forEach(clearTimeout);
      out.disconnect(); // naplánovaná klepnutí už nezazní
      resolve(null);
    });
  });
}

/** Metronom: přízvuk na první době, klepání se plánuje dopředu, takže neujíždí. */
export class Metronome {
  private timer = 0;
  private out: GainNode | null = null;
  get playing() {
    return this.timer !== 0;
  }
  /** `from` = čas první doby (naváže na odpočet), `volume` 0..1 */
  start(bpm: number, beats: number, onBeat: (first: boolean) => void, from?: number, volume = 1) {
    this.stop();
    const c = audioCtx();
    const out = c.createGain();
    out.gain.value = volume;
    out.connect(c.destination);
    this.out = out;
    const n = Math.max(1, Math.round(beats));
    let next = from ?? c.currentTime + 0.1;
    let i = 0;
    const plan = () => {
      // karta na pozadí časovač brzdí: zmeškané doby přeskočit, ne dohánět
      while (next < c.currentTime - 0.05) {
        next += 60 / bpm;
        i++;
      }
      while (next < c.currentTime + 0.2) {
        const first = i % n === 0;
        click(out, next, first);
        setTimeout(() => this.out === out && onBeat(first), Math.max(0, (next - c.currentTime) * 1000));
        next += 60 / bpm;
        i++;
      }
    };
    plan();
    this.timer = window.setInterval(plan, 50);
  }
  stop() {
    clearInterval(this.timer);
    this.timer = 0;
    this.out?.disconnect();
    this.out = null;
  }
}

function pickMime(): string {
  const prefs = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus", "audio/aac"];
  for (const m of prefs) if (typeof MediaRecorder !== "undefined" && MediaRecorder.isTypeSupported?.(m)) return m;
  return "";
}

export function extFor(mime: string): string {
  if (mime.includes("webm")) return ".webm";
  if (mime.includes("mp4") || mime.includes("aac")) return ".m4a";
  if (mime.includes("ogg")) return ".ogg";
  return ".webm";
}

export class Recorder {
  private stream: MediaStream | null = null;
  private rec: MediaRecorder | null = null;
  private chunks: Blob[] = [];
  private analyser: AnalyserNode | null = null;
  mime = "";

  /** Požádá o mikrofon. Hudba potřebuje vypnuté potlačení šumu a automatické zesílení. */
  async open() {
    if (!navigator.mediaDevices?.getUserMedia) throw new Error("Tento prohlížeč neumí nahrávat. Zkuste Chrome, Safari nebo Firefox.");
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false, channelCount: 1 },
      });
    } catch (e) {
      const name = (e as DOMException).name;
      if (name === "NotAllowedError") throw new Error("Prohlížeč nedovolil použít mikrofon. Povolte ho v nastavení stránky.");
      if (name === "NotFoundError") throw new Error("Nenašel jsem žádný mikrofon.");
      throw e;
    }
    const c = audioCtx();
    const src = c.createMediaStreamSource(this.stream);
    this.analyser = c.createAnalyser();
    this.analyser.fftSize = 1024;
    src.connect(this.analyser);
  }

  /** Hlasitost 0..1 pro ukazatel. */
  level(): number {
    if (!this.analyser) return 0;
    const buf = new Float32Array(this.analyser.fftSize);
    this.analyser.getFloatTimeDomainData(buf);
    let s = 0;
    for (const v of buf) s += v * v;
    const rms = Math.sqrt(s / buf.length);
    return Math.min(1, Math.max(0, (20 * Math.log10(rms + 1e-9) + 60) / 60));
  }

  start() {
    if (!this.stream) throw new Error("Mikrofon není připravený.");
    this.mime = pickMime();
    this.chunks = [];
    this.rec = new MediaRecorder(this.stream, this.mime ? { mimeType: this.mime, audioBitsPerSecond: 128000 } : undefined);
    this.mime = this.rec.mimeType || this.mime;
    this.rec.ondataavailable = (e) => e.data.size && this.chunks.push(e.data);
    this.rec.start(1000);
  }

  stop(): Promise<Blob> {
    return new Promise((resolve) => {
      if (!this.rec) return resolve(new Blob());
      this.rec.onstop = () => resolve(new Blob(this.chunks, { type: this.mime || "audio/webm" }));
      this.rec.stop();
    });
  }

  close() {
    this.stream?.getTracks().forEach((t) => t.stop());
    this.stream = null;
    this.rec = null;
  }
}
