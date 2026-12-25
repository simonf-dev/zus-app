export type Status = "ok" | "warn" | "error" | "missing" | "extra" | "uncertain" | "unplayed";

export interface NoteResult {
  kind: "note" | "extra";
  measure: string;
  measure_idx: number;
  note_index: number;
  tied?: [number, number][];
  expected_pitch?: string;
  played_pitch?: string;
  cents?: number | null;
  onset_ms: number | null;
  end_ms?: number | null;
  onset_dev_ms?: number | null;
  status: Status;
  pitch_status?: string;
  rhythm_status?: string;
  confidence: number;
}

export interface MeasureResult {
  measure: string;
  measure_idx: number;
  status: "ok" | "warn" | "error" | "uncertain";
  start_ms: number;
  end_ms: number;
  tempo_bpm: number | null;
  tempo_flag: "faster" | "slower" | null;
  issues: string[];
  counts: Record<string, number>;
}

export interface AnalysisResult {
  notes: NoteResult[];
  measures: MeasureResult[];
  tempo: { expected_bpm: number; played_bpm: number | null; ratio: number | null; text: string | null };
  tuning: { offset_cents: number; applied_cents: number };
  summary: { text: string; measures_to_fix: number; measures_warn: number;
    tips?: string[]; tempo_text: string | null };
  audio: { duration_s: number };
  timings_s: Record<string, number>;
  pitch_backend: string;
  mismatch?: boolean;
}

export interface Assignment {
  title: string;
  tempo_bpm: number;
  beats_per_measure: number;
  preset: string;
  thresholds: { cents_ok: number; cents_err: number; skip?: string[]; custom?: boolean };
  n_notes: number;
  created_at: string;
  teacher_url?: string;
  students?: { id: string; name: string; url: string }[];
  student?: { name: string; home_token: string };
  teacher_token?: string;
  submissions?: SubmissionSummary[];
}

export interface SubmissionSummary {
  id: string;
  created_at: string;
  status: "queued" | "processing" | "done" | "failed";
  error: string | null;
  summary: string | null;
  duration_s: number | null;
  student_name?: string | null;
}

export interface Submission extends SubmissionSummary {
  result: AnalysisResult | null;
  queue_position?: number;
}

export interface Recording extends SubmissionSummary {
  title: string;
  teacher_token: string;
  student_id: string | null;
  measures_to_fix: number | null;
  measures_warn: number | null;
  played_bpm: number | null;
  mismatch: number | null;
}

export interface Student {
  id: string;
  name: string;
  url: string;
  created_at: string;
  n_submissions: number;
  total_s: number | null;
  last_submission_at: string | null;
}

export interface Overview {
  stats: { assignments: number; submissions: number; week: number; pending: number; failed: number };
  assignments: (Assignment & { id: string; n_submissions: number; last_submission_at: string | null })[];
  recent: Recording[];
  students: Student[];
}

interface AssignedTask {
  title: string;
  tempo_bpm: number;
  n_submissions: number;
  last_submission_at: string | null;
}

export interface StudentDetail {
  student: Pick<Student, "id" | "name" | "url" | "created_at">;
  assignments: (AssignedTask & { teacher_token: string })[];
  available: { id: string; title: string }[];
  submissions: Recording[];
}

export interface PupilHome {
  name: string;
  assignments: (AssignedTask & { token: string })[];
}

export interface Piece {
  id: string;
  title: string;
  composer: string;
  tempo_bpm: number;
}
