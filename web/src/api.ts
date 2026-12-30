export type Image = {
  id: string;
  sha256: string;
  original_name: string;
  status: "received" | "thumbnailed" | "indexed" | "failed";
  width: number | null;
  height: number | null;
  taken_at: string | null;
  is_screenshot: boolean | null;
  place?: string | null; // 都道府県・国（例: 沖縄県、アメリカ合衆国 ハワイ州）
  created_at: string;
  thumbnail_url: string | null;
  preview_url: string | null;
  original_url: string;
  failed_stage?: "thumbnail" | "index";
  last_error?: string;
  score?: number;
};

// place: 検索の言葉から読み取った場所。その場所の写真（count 件）を先に並べている
export type PlaceHit = { name: string; word: string; count: number };
export type SearchResult = {
  results: Image[];
  indexed: boolean;
  took_ms: number;
  embed_ms: number;
  place?: PlaceHit | null;
};
export type SimilarResult = { results: Image[]; took_ms: number };
// 検索の絞り込み。year は写真の日付（撮影日時、なければ写真アプリの日付、なければアップロード日）の年。
// person は名前を付けた人（その人が写っている写真だけにする。ADR 0027）
export type Filters = { year: number | null; noScreenshots: boolean; person: number | null };
export const NO_FILTERS: Filters = { year: null, noScreenshots: false, person: null };
export type YearCount = { year: number; count: number };

function filterParams(p: URLSearchParams, f: Filters) {
  if (f.year != null) p.set("year", String(f.year));
  if (f.noScreenshots) p.set("no_screenshots", "true");
  if (f.person != null) p.set("person", String(f.person));
  return p;
}
export type Cursor = string; // 一覧の続きを取るための値（中身は API が決める）
export type Status = { counts: Record<Image["status"], number>; total: number };
// ピープル（ADR 0025）。cover_url・url は顔の切り抜き
export type Person = { id: number; name: string; photos: number | null; cover_url: string | null; is_child: boolean };
export type FaceCluster = { cluster: number; faces: number; photos: number; cover_url: string | null };
// 代表写真の候補（ADR 0028）。chosen は本人が選んだ顔で、null なら auto（自動の1位）が代表。scored が false なら、まだ写りの良さで並んでいない
export type CoverCandidates = {
  chosen: number | null;
  auto: number | null;
  scored: boolean;
  is_child: boolean;
  faces: { id: number; url: string }[];
  next: number | null;
};
export type PersonImages = { person: { id: number; name: string }; images: Image[]; total: number; next: number | null };
export type UploadResult = { name: string; result: "new" | "duplicate" | "error"; error?: string };

// サーバーのインデックスの前処理と同じ長辺の上限（MAX_SIDE）。値を変えたらそろえる
const QUERY_MAX_SIDE = 1280;

// 送る前に長辺を QUERY_MAX_SIDE に縮める。iPhone の写真（3〜4MB）をそのまま送ると、Tailscale の中継を通るときに
// 10秒以上かかっていた（2026-12-08）。サーバーも同じ大きさに縮めるので、結果はほとんど変わらない。
// ブラウザが読めない形式（Safari 以外の HEIC など）や、すでに小さい画像はそのまま送る
async function shrinkImage(file: File): Promise<Blob> {
  try {
    const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" }); // EXIF の回転を反映する
    const scale = QUERY_MAX_SIDE / Math.max(bitmap.width, bitmap.height);
    if (scale >= 1 && file.size < 1_500_000) {
      bitmap.close();
      return file;
    }
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(bitmap.width * Math.min(1, scale));
    canvas.height = Math.round(bitmap.height * Math.min(1, scale));
    const ctx = canvas.getContext("2d")!;
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    bitmap.close();
    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.92));
    return blob ?? file;
  } catch {
    return file;
  }
}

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
  // noPlace: 言葉の中の地名を、場所として読まない。q が空でも、人を選んでいればその人の写真を新しい順に返す
  search: (q: string, filters: Filters = NO_FILTERS, noPlace = false, limit = 60) => {
    const p = filterParams(new URLSearchParams({ q, limit: String(limit) }), filters);
    if (noPlace) p.set("no_place", "true");
    return fetch(`/api/search?${p}`).then((r) => json<SearchResult>(r));
  },
  // 保存してあるベクトルで、この写真に見た目の近い写真を探す（この写真自身は含まない）
  similar: (id: string, filters: Filters = NO_FILTERS, limit = 60) =>
    fetch(`/api/images/${id}/similar?${filterParams(new URLSearchParams({ limit: String(limit) }), filters)}`).then(
      (r) => json<SimilarResult>(r),
    ),
  // 画像に見た目の近い写真を探す。画像は保存されない。CPU では10秒ほどかかる
  searchImage: async (file: File, filters: Filters = NO_FILTERS, limit = 60) => {
    const form = new FormData();
    form.append("file", await shrinkImage(file), "query"); // ファイル名は送らない
    return fetch(`/api/search/image?${filterParams(new URLSearchParams({ limit: String(limit) }), filters)}`, {
      method: "POST",
      body: form,
    }).then((r) => json<SearchResult>(r));
  },
  // 写真の日付の年ごとの枚数（検索できる写真だけ）
  years: () => fetch("/api/years").then((r) => json<{ years: YearCount[] }>(r)),
  // order=taken は撮影日時、added はアップロードした日時の新しい順。続きは next を cursor に渡す
  list: (params: { status?: string; order?: "taken" | "added"; cursor?: Cursor | null; limit?: number } = {}) => {
    const p = new URLSearchParams();
    if (params.status) p.set("status", params.status);
    if (params.order) p.set("order", params.order);
    if (params.cursor) p.set("cursor", params.cursor);
    p.set("limit", String(params.limit ?? 60));
    return fetch(`/api/images?${p}`).then((r) => json<{ images: Image[]; next: Cursor | null }>(r));
  },
  // 名前を付けた人と、名前のない顔のまとまり
  people: () => fetch("/api/people").then((r) => json<{ people: Person[]; clusters: FaceCluster[] }>(r)),
  clusterFaces: (cluster: number) =>
    fetch(`/api/people/clusters/${cluster}`).then((r) => json<{ cluster: number; faces: { id: number; url: string }[] }>(r)),
  // まとまりに名前を付ける。同じ名前の人がいれば、その人に足す
  namePerson: (cluster: number, name: string, isChild: boolean) =>
    fetch("/api/people", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cluster, name, is_child: isChild }),
    }).then((r) => json<{ id: number; name: string; added_faces: number }>(r)),
  // 同じ名前の人がいると 409。merge なら、その人にまとめる（返る id はまとめた先の人）
  renamePerson: (id: number, name: string, merge = false) =>
    fetch(`/api/people/${id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, merge }),
    }).then(async (r) => {
      if (r.status === 409) return { conflict: true as const };
      return { conflict: false as const, ...(await json<{ id: number; name: string }>(r)) };
    }),
  // 名前を消す。顔は名前のない状態に戻る
  deletePerson: (id: number) => fetch(`/api/people/${id}`, { method: "DELETE" }).then((r) => json<{ deleted: boolean }>(r)),
  // その人の顔（自動で結び付けた顔、小さい顔から）
  personFaces: (id: number, offset = 0, limit = 60) =>
    fetch(`/api/people/${id}/faces?offset=${offset}&limit=${limit}`).then((r) =>
      json<{ faces: { id: number; url: string; auto: boolean }[]; total: number; next: number | null }>(r),
    ),
  // 「この人ではない」顔を外す
  removeFaces: (id: number, faceIds: number[]) =>
    fetch(`/api/people/${id}/faces/remove`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ face_ids: faceIds }),
    }).then((r) => json<{ removed: number }>(r)),
  personCover: (id: number, offset = 0, limit = 12) =>
    fetch(`/api/people/${id}/cover?offset=${offset}&limit=${limit}`).then((r) => json<CoverCandidates>(r)),
  // 代表写真を選ぶ。null なら自動に戻す
  setCover: (id: number, faceId: number | null) =>
    fetch(`/api/people/${id}/cover`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ face_id: faceId }),
    }).then((r) => json<{ chosen: number | null }>(r)),
  setChild: (id: number, isChild: boolean) =>
    fetch(`/api/people/${id}/child`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ is_child: isChild }),
    }).then((r) => json<{ is_child: boolean }>(r)),
  personImages: (id: number, offset = 0, limit = 120) =>
    fetch(`/api/people/${id}/images?offset=${offset}&limit=${limit}`).then((r) => json<PersonImages>(r)),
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
