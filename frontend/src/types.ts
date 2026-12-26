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

/** Jedna pojmenovaná chyba: která nota a co se s ní stalo. */
export interface Detail {
  kind: string;
  severity: "error" | "warn" | "info";
  measure: string;
  measure_idx: number;
  note_index: number | null;
  text: string;
  played?: string | null;
  start_ms: number;
  end_ms: number;
}

export interface Badge {
  key: string;
  name: string;
  what: string;
  level: number;
  levels: number;
  value: number;
  next: number | null;
}

export interface Badges {
  streak: number;
  items: Badge[];
}

export interface MeasureResult {
  details?: Detail[];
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
  /** noty v PDF: jen nahrávka k poslechu, bez hodnocení */
  audio_only?: boolean;
  notes: NoteResult[];
  measures: MeasureResult[];
  /** co se kontrolovalo */
  checks?: string[];
  clean?: Detail[];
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
  thresholds: { cents_ok: number; cents_err: number; skip?: string[]; custom?: boolean; levels?: Record<string, string> };
  n_notes: number;
  created_at: string;
  goal: number | null;
  ended_at: string | null;
  note: string | null;
  has_sample: boolean;
  /** počet stránek u not v PDF, 0 = MusicXML s hodnocením */
  pages: number;
  student: { id: string; name: string } | null;
  played: number;
}

export interface PupilTask extends Assignment {
  /** co chce žák vidět; výchozí je volba učitele */
  checks: string[];
  badges: Badges;
  submissions: SubmissionSummary[];
}

export interface TeacherTask extends Assignment {
  history: (Review & { held_at: string })[];
  submissions: Recording[];
}

export interface SubmissionSummary {
  id: string;
  created_at: string;
  status: "queued" | "processing" | "done" | "failed";
  error: string | null;
  summary: string | null;
  duration_s: number | null;
  student_name?: string | null;
  comment: string | null;
  comment_seen?: number;
  starred: number;
  measures_to_fix?: number | null;
  measures_played?: number | null;
  measures_total?: number | null;
  mismatch?: number | null;
}

export interface Submission extends SubmissionSummary {
  result: AnalysisResult | null;
  queue_position?: number;
}

export interface Recording extends SubmissionSummary {
  title: string;
  teacher_token: string;
  student_id: string | null;
  teacher_seen: number;
  measures_to_fix: number | null;
  measures_warn: number | null;
  played_bpm: number | null;
  audio_only: number | null;
  mismatch: number | null;
}

export interface Student {
  id: string;
  name: string;
  username: string | null;
  created_at: string;
  n_submissions: number;
  total_s: number | null;
  last_submission_at: string | null;
}

export interface Goal {
  goal: number | null;
  played: number;
}

/** Jak úkol dopadl mezi dvěma hodinami a co s ním dál. */
export interface Review extends Goal {
  id: string;
  title: string;
  keep: boolean;
  next_goal: number | null;
}

export interface Lesson {
  id: string;
  held_at: string;
  next_date: string | null;
  note: string;
  private_note: string;
  review: Review[];
}

export interface Overview {
  recent: Recording[];
  students: (Student & { goals: Goal[]; next_date: string | null })[];
  pieces: Pieces;
}

interface AssignedTask extends Goal {
  /** 0 = neurčené (noty v PDF) */
  ended_at: string | null;
  title: string;
  tempo_bpm: number;
  n_submissions: number;
  last_submission_at: string | null;
}

export interface StudentDetail {
  student: Pick<Student, "id" | "name" | "username" | "created_at">;
  assignments: (AssignedTask & { teacher_token: string; pages: number; preset: string; thresholds: Assignment["thresholds"]; note: string | null })[];
  lessons: Lesson[];
  badges: Badges;
  pieces: Pieces;
  submissions: Recording[];
}

export interface PupilHome {
  name: string;
  badges: Badges;
  lesson: Pick<Lesson, "held_at" | "next_date" | "note"> | null;
  assignments: (AssignedTask & { token: string; new_comments: number })[];
}

export interface Me {
  username: string;
  role: "teacher" | "student";
  name: string | null;
  default_password: boolean;
}

export interface Login {
  username: string;
  password: string;
}

export interface Piece {
  id: string;
  title: string;
  composer?: string | null;
  tempo_bpm: number;
  has_sample?: boolean;
  pdf?: boolean;
  pages?: number;
  mine?: boolean;
}

export interface Pieces {
  mine: Piece[];
  library: Piece[];
}
