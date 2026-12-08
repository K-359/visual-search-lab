export type Image = {
  id: string;
  sha256: string;
  original_name: string;
  status: "received" | "thumbnailed" | "indexed" | "failed";
  width: number | null;
  height: number | null;
  taken_at: string | null;
  is_screenshot: boolean | null;
  created_at: string;
  thumbnail_url: string | null;
  preview_url: string | null;
  original_url: string;
  failed_stage?: "thumbnail" | "index";
  last_error?: string;
  score?: number;
};

export type SearchResult = { results: Image[]; indexed: boolean; took_ms: number; embed_ms: number };
export type SimilarResult = { results: Image[]; took_ms: number };
export type Cursor = string; // 一覧の続きを取るための値（中身は API が決める）
export type Status = { counts: Record<Image["status"], number>; total: number };
export type UploadResult = { name: string; result: "new" | "duplicate" | "error"; error?: string };

async function json<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail = `${res.status}`;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {
      /* 本文がJSONでない */
    }
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return res.json() as Promise<T>;
}

export const api = {
  search: (q: string, limit = 60) =>
    fetch(`/api/search?${new URLSearchParams({ q, limit: String(limit) })}`).then((r) => json<SearchResult>(r)),
  // 保存してあるベクトルで、この写真に見た目の近い写真を探す（この写真自身は含まない）
  similar: (id: string, limit = 60) =>
    fetch(`/api/images/${id}/similar?limit=${limit}`).then((r) => json<SimilarResult>(r)),
  // order=taken は撮影日時、added はアップロードした日時の新しい順。続きは next を cursor に渡す
  list: (params: { status?: string; order?: "taken" | "added"; cursor?: Cursor | null; limit?: number } = {}) => {
    const p = new URLSearchParams();
    if (params.status) p.set("status", params.status);
    if (params.order) p.set("order", params.order);
    if (params.cursor) p.set("cursor", params.cursor);
    p.set("limit", String(params.limit ?? 60));
    return fetch(`/api/images?${p}`).then((r) => json<{ images: Image[]; next: Cursor | null }>(r));
  },
  status: () => fetch("/api/status").then((r) => json<Status>(r)),
  retry: (id: string) => fetch(`/api/images/${id}/retry`, { method: "POST" }).then((r) => json<Image>(r)),
  upload: (files: File[]) => {
    const form = new FormData();
    files.forEach((f) => form.append("files", f, f.name));
    form.append("source", "web");
    return fetch("/api/images", { method: "POST", body: form }).then((r) => json<{ results: UploadResult[] }>(r));
  },
  // CPU機を止めるよう頼む（ADR 0020）。stopping が null なら、CPU機から返事がなかった
  stop: () =>
    fetch("/api/system/stop", { method: "POST" }).then((r) => json<{ stopping: boolean | null; message: string }>(r)),
};
