import type { AnalysisResult, MeasureResult, NoteResult } from "./types";

export const STATUS_COLORS: Record<string, string>;
export const STATUS_LABELS: Record<string, string>;
export const MARKS: Record<string, [string, string]>;

export interface ScoreHandle {
  osmd: unknown;
  setActive(measureIdx: number): void;
  select(m: MeasureResult, note: NoteResult | null): void;
  /** null = podle šířky */
  setZoom(zoom: number | null): void;
  destroy(): void;
}

export function renderScore(
  OSMD: unknown,
  container: HTMLElement,
  xml: string,
  result: AnalysisResult | null,
  opts?: { onSelect?: (m: MeasureResult, note: NoteResult | null) => void; zoom?: number },
): Promise<ScoreHandle>;

export function segmentPlayer(audio: HTMLAudioElement): {
  play(startMs: number, endMs: number): void;
  stop(): void;
};
