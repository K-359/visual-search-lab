import type { Page, Route } from "@playwright/test";
import type { CoverCandidates, FaceCluster, Image, Person, PersonImages, SearchResult, Status, UploadResult } from "../src/api";

/** 合成の人。faces は顔の ID で、写りの良い順 */
type FakePerson = { id: number; name: string; is_child: boolean; faces: number[]; chosen: number | null };

const uuid = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;

function image(n: number, over: Partial<Image> = {}): Image {
  const id = uuid(n);
  return {
    id,
    sha256: String(n).padStart(64, "0"),
    original_name: `IMG_${String(n).padStart(4, "0")}.HEIC`,
    status: "indexed",
    width: 300,
    height: 400,
    taken_at: `2026-05-${String((n % 28) + 1).padStart(2, "0")}T10:00:00`,
    is_screenshot: false,
    created_at: "2026-06-01T00:00:00+00:00",
    thumbnail_url: `/api/images/${id}/thumbnail`,
    preview_url: `/api/images/${id}/preview`,
    original_url: `/api/images/${id}/original`,
    ...over,
  };
}

const range = (from: number, n: number) => Array.from({ length: n }, (_, i) => from + i);
const faceUrl = (id: number) => `/api/faces/${id}/thumbnail`;
const picture = (n: number) =>
  `<svg xmlns="http://www.w3.org/2000/svg" width="300" height="400"><rect width="300" height="400" fill="hsl(${(n * 47) % 360} 50% 60%)"/><text x="20" y="60" font-size="40">${n}</text></svg>`;

/**
 * 偽物の API。画面からの通信をすべて受け止め、合成のデータを返す（写真も名前も本物は使わない）。
 * 返す形は src/api.ts の型に合わせるので、画面が使う型が変わると e2e:typecheck が失敗する
 */
export class FakeApi {
  photos = range(1, 300).map((n) => image(n));
  failed = [image(900, { status: "failed", failed_stage: "index", last_error: "RuntimeError" })];
  people: FakePerson[] = [
    { id: 1, name: "花子", is_child: false, faces: range(100, 40), chosen: null },
    { id: 2, name: "太郎", is_child: false, faces: range(200, 6), chosen: null },
    // 一覧がスクロールできるだけの人数にする
    ...range(3, 40).map((id) => ({ id, name: `合成${id}`, is_child: false, faces: [id * 1000], chosen: null })),
  ];
  clusters = [{ cluster: 1, faces: range(300, 5) }];
  counts: Status["counts"] = { received: 0, thumbnailed: 0, indexed: 300, failed: 1 };

  /** 受けた通信（"GET /api/people" の形。クエリと本文も持つ） */
  calls: { key: string; query: URLSearchParams; body: unknown }[] = [];
  /** 用意していない通信。1つでもあればテストを失敗にする（fixtures.ts） */
  unexpected: string[] = [];
  /** "GET /api/people" → 返すステータス。ここに入れた通信は失敗させる */
  failing = new Map<string, number>();
  /** "POST /api/people" → 返すのを止めておく約束 */
  holding = new Map<string, Promise<void>>();

  async install(page: Page): Promise<void> {
    await page.route("**/api/**", (route) => this.handle(route));
  }

  called(key: string) {
    return this.calls.filter((c) => c.key === key);
  }

  private person(p: FakePerson): Person {
    return { id: p.id, name: p.name, photos: p.faces.length, is_child: p.is_child, cover_url: faceUrl(p.chosen ?? p.faces[0]) };
  }

  private async handle(route: Route): Promise<void> {
    const req = route.request();
    const url = new URL(req.url());
    const key = `${req.method()} ${url.pathname}`;
    const media = url.pathname.match(/^\/api\/(?:images\/.*?0*(\d+)|faces\/(\d+))\/(?:thumbnail|preview|original)$/);
    if (media) return route.fulfill({ contentType: "image/svg+xml", body: picture(Number(media[1] ?? media[2])) });

    let body: any = null;
    if (req.headers()["content-type"]?.includes("json")) body = req.postDataJSON();
    this.calls.push({ key, query: url.searchParams, body });
    await this.holding.get(key);
    const status = this.failing.get(key);
    if (status) return route.fulfill({ status, json: { detail: `失敗 ${status}` } });

    const res = this.answer(req.method(), url.pathname, url.searchParams, body, req.postData() ?? "");
    if (res === undefined) {
      this.unexpected.push(key);
      return route.fulfill({ status: 501, json: { detail: "用意していない API" } });
    }
    if (res === "conflict") return route.fulfill({ status: 409, json: { detail: "同じ名前の人がいます" } });
    return route.fulfill({ json: res });
  }

  private answer(method: string, path: string, q: URLSearchParams, body: any, raw: string): object | "conflict" | undefined {
    const offset = Number(q.get("offset") ?? 0);
    const limit = Number(q.get("limit") ?? 60);
    const is = (m: string, p: RegExp) => (method === m ? path.match(p) : null);

    if (is("GET", /^\/api\/status$/)) return { counts: this.counts, total: 301 } satisfies Status;
    if (is("GET", /^\/api\/years$/)) return { years: [{ year: 2026, count: 200 }, { year: 2025, count: 100 }] };
    if (is("GET", /^\/api\/images$/)) {
      if (q.get("status") === "failed") return { images: this.failed, next: null };
      const from = Number(q.get("cursor") ?? 0);
      return { images: this.photos.slice(from, from + limit), next: from + limit < this.photos.length ? String(from + limit) : null };
    }
    if (is("POST", /^\/api\/images$/)) {
      const names = [...raw.matchAll(/filename="([^"]+)"/g)].map((m) => m[1]);
      return { results: names.map((name): UploadResult => ({ name, result: name.startsWith("dup") ? "duplicate" : "new" })) };
    }
    if (is("GET", /^\/api\/images\/[^/]+\/similar$/)) return { results: this.photos.slice(50, 60), took_ms: 20 };
    if (is("POST", /^\/api\/images\/[^/]+\/retry$/)) return this.failed.pop() ?? {};
    if (is("GET", /^\/api\/search$/)) {
      const results = q.get("q") === "ないもの" ? [] : this.photos.slice(0, q.has("person") ? 3 : 24);
      return { results, indexed: true, took_ms: 300, embed_ms: 200, place: null } satisfies SearchResult;
    }
    if (is("POST", /^\/api\/system\/stop$/)) return { stopping: true, message: "停止します。1分ほどで止まります" };

    if (is("GET", /^\/api\/people$/)) {
      const clusters = this.clusters.map(
        (c): FaceCluster => ({ cluster: c.cluster, faces: c.faces.length, photos: c.faces.length, cover_url: faceUrl(c.faces[0]) }),
      );
      return { people: this.people.map((p) => this.person(p)), clusters };
    }
    if (is("GET", /^\/api\/people\/clusters\/1$/)) return { cluster: 1, faces: this.clusters[0].faces.map((id) => ({ id, url: faceUrl(id) })) };
    if (is("POST", /^\/api\/people$/)) {
      const [c] = this.clusters.splice(0, 1);
      const p = { id: 99, name: body.name as string, is_child: false, faces: c.faces, chosen: null };
      this.people.push(p);
      return { id: p.id, name: p.name, added_faces: c.faces.length };
    }

    const m = path.match(/^\/api\/people\/(\d+)(?:\/(.+))?$/);
    const p = m && this.people.find((x) => x.id === Number(m[1]));
    if (!p) return undefined;
    const page = <T>(all: T[]) => ({ items: all.slice(offset, offset + limit), next: offset + limit < all.length ? offset + limit : null });
    switch (`${method} ${m[2] ?? ""}`) {
      case "GET images": {
        const { items, next } = page(this.photos.slice(0, p.faces.length));
        return { person: { id: p.id, name: p.name }, images: items, total: p.faces.length, next } satisfies PersonImages;
      }
      case "GET faces": {
        const { items, next } = page([...p.faces].reverse());
        return { faces: items.map((id) => ({ id, url: faceUrl(id), auto: false })), total: p.faces.length, next };
      }
      case "POST faces/remove":
        p.faces = p.faces.filter((id) => !body.face_ids.includes(id));
        return { removed: body.face_ids.length };
      case "GET cover": {
        const { items, next } = page(p.faces);
        const faces = items.map((id) => ({ id, url: faceUrl(id) }));
        return { chosen: p.chosen, auto: p.faces[0], scored: true, is_child: p.is_child, faces, next } satisfies CoverCandidates;
      }
      case "PUT cover":
        p.chosen = body.face_id;
        return { chosen: p.chosen };
      case "PUT child":
        p.is_child = body.is_child;
        return { is_child: p.is_child };
      case "PATCH ": {
        const other = this.people.find((x) => x.name === body.name && x !== p);
        if (other && !body.merge) return "conflict";
        if (other) {
          other.faces.push(...p.faces);
          this.people = this.people.filter((x) => x !== p);
          return { id: other.id, name: other.name };
        }
        p.name = body.name;
        return { id: p.id, name: p.name };
      }
      case "DELETE ":
        this.people = this.people.filter((x) => x !== p);
        return { id: p.id, deleted: true };
    }
    return undefined;
  }
}
