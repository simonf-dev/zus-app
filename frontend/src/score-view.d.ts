import type { AnalysisResult, MeasureResult } from "./types";

export const STATUS_COLORS: Record<string, string>;
export const STATUS_LABELS: Record<string, string>;

export interface ScoreHandle {
  osmd: unknown;
  setActive(measureIdx: number): void;
  destroy(): void;
}

export function renderScore(
  OSMD: unknown,
  container: HTMLElement,
  xml: string,
  result: AnalysisResult | null,
  opts?: { onMeasureClick?: (m: MeasureResult) => void; zoom?: number },
): Promise<ScoreHandle>;

export function segmentPlayer(audio: HTMLAudioElement): {
  play(startMs: number, endMs: number): void;
  stop(): void;
};
