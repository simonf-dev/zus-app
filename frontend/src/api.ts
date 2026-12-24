import type { Assignment, Overview, Submission } from "./types";

export type Role = "student" | "teacher";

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
    throw new Error(msg);
  }
  return r.json() as Promise<T>;
}

export const api = {
  overview: (key: string) => req<Overview>("/api/admin/overview", { headers: { "X-Admin-Key": encodeURIComponent(key) } }),
  deleteAssignment: (key: string, id: string) => req<{ ok: boolean }>(`/api/admin/assignments/${id}`, { method: "DELETE", headers: { "X-Admin-Key": encodeURIComponent(key) } }),
  createAssignment: (form: FormData) => req<Assignment>("/api/assignments", { method: "POST", body: form }),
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
