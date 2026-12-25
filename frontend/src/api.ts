import type { Assignment, Login, Me, Overview, Piece, PupilHome, StudentDetail, Submission } from "./types";

export type Role = "student" | "teacher";

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const r = await fetch(url, init);
  if (!r.ok) {
    let msg = `Chyba ${r.status}`;
    try {
      const j = await r.json();
      if (j.detail) msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
    } catch {
      /* ignore */
    }
    throw new ApiError(msg, r.status);
  }
  return r.json() as Promise<T>;
}

function call<T = { ok: boolean }>(path: string, method = "GET", data?: Record<string, string>): Promise<T> {
  return req<T>("/api" + path, { method, body: data && new URLSearchParams(data) });
}
const admin = <T = { ok: boolean }>(path: string, method?: string, data?: Record<string, string>) => call<T>("/admin" + path, method, data);
const task = (role: Role, token: string, path = "") => `/${role}/${encodeURIComponent(token)}${path}`;

export const api = {
  me: () => call<Me>("/me"),
  login: (username: string, password: string) => call<Me>("/login", "POST", { username, password }),
  logout: () => call("/logout", "POST"),
  changePassword: (old: string, next: string) => call("/me/password", "POST", { old, new: next }),
  overview: () => admin<Overview>("/overview"),
  createDemo: () => admin("/demo", "POST"),
  deleteAssignment: (id: string) => admin(`/assignments/${id}`, "DELETE"),
  createStudent: (name: string) => admin<{ id: string; login: Login }>("/students", "POST", { name }),
  newLogin: (id: string) => admin<Login>(`/students/${id}/login`, "POST"),
  student: (id: string) => admin<StudentDetail>(`/students/${id}`),
  deleteStudent: (id: string) => admin(`/students/${id}`, "DELETE"),
  assign: (studentId: string, assignmentId: string) => admin(`/students/${studentId}/assignments`, "POST", { assignment_id: assignmentId }),
  library: () => req<Piece[]>("/api/library"),
  createAssignment: (form: FormData) => req<Assignment>("/api/assignments", { method: "POST", body: form }),
  setRating: (token: string, form: FormData) => req<{ requeued: number }>(`/api/teacher/${encodeURIComponent(token)}/settings`, { method: "POST", body: form }),
  home: () => call<PupilHome>("/home"),
  setSample: (token: string, file: File) => {
    const body = new FormData();
    body.append("audio", file);
    return req<{ ok: boolean }>("/api" + task("teacher", token, "/sample"), { method: "POST", body });
  },
  deleteSample: (token: string) => call(task("teacher", token, "/sample"), "DELETE"),
  sampleUrl: (role: Role, token: string) => "/api" + task(role, token, "/sample"),
  comment: (token: string, id: string, text: string) => call(task("teacher", token, `/submissions/${id}/comment`), "POST", { text }),
  star: (token: string, id: string, on: boolean) => call(task("student", token, `/submissions/${id}/star`), "POST", { on: String(on) }),
  commentSeen: (token: string, id: string) => call(task("student", token, `/submissions/${id}/seen`), "POST"),
  assignment: (role: Role, token: string) => req<Assignment>(`/api/${role}/${encodeURIComponent(token)}`),
  score: async (role: Role, token: string) => {
    const r = await fetch(`/api/${role}/${encodeURIComponent(token)}/score`);
    if (!r.ok) throw new Error("Noty se nepodařilo načíst.");
    return r.text();
  },
  submission: (role: Role, token: string, id: string) => req<Submission>(`/api/${role}/${encodeURIComponent(token)}/submissions/${id}`),
  audioUrl: (role: Role, token: string, id: string) => `/api/${role}/${encodeURIComponent(token)}/submissions/${id}/audio`,
  deleteSubmission: (token: string, id: string) => req<{ ok: boolean }>(`/api/teacher/${encodeURIComponent(token)}/submissions/${id}`, { method: "DELETE" }),
  upload(token: string, blob: Blob, filename: string, onProgress?: (f: number) => void): Promise<{ id: string }> {
    // XHR kvůli průběhu nahrávání na pomalém mobilním připojení
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", `/api/student/${encodeURIComponent(token)}/submissions`);
      xhr.upload.onprogress = (e) => e.lengthComputable && onProgress?.(e.loaded / e.total);
      xhr.onload = () => {
        try {
          const j = JSON.parse(xhr.responseText);
          if (xhr.status >= 200 && xhr.status < 300) resolve(j);
          else reject(new Error(j.detail || `Chyba ${xhr.status}`));
        } catch {
          reject(new Error(`Chyba ${xhr.status}`));
        }
      };
      xhr.onerror = () => reject(new Error("Nahrávku se nepodařilo odeslat. Zkontrolujte připojení."));
      const fd = new FormData();
      fd.append("audio", blob, filename);
      xhr.send(fd);
    });
  },
};

export async function waitForResult(role: Role, token: string, id: string, onTick?: (s: Submission) => void): Promise<Submission> {
  for (;;) {
    const s = await api.submission(role, token, id);
    onTick?.(s);
    if (s.status === "done" || s.status === "failed") return s;
    await new Promise((r) => setTimeout(r, 1500));
  }
}
