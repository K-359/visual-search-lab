import { useCallback, useEffect, useRef, useState } from "react";
import { api, type Image, type Status, type UploadResult } from "./api";

type Tab = "search" | "recent" | "upload" | "status";
const TABS: [Tab, string][] = [
  ["search", "検索"],
  ["recent", "最近"],
  ["upload", "追加"],
  ["status", "状況"],
];

export default function App() {
  const [tab, setTab] = useState<Tab>("search");
  const [viewing, setViewing] = useState<Image | null>(null);
  return (
    <div className="app">
      <nav className="tabs">
        {TABS.map(([t, label]) => (
          <button key={t} className={t === tab ? "on" : ""} onClick={() => setTab(t)}>
            {label}
          </button>
        ))}
      </nav>
      <main>
        {tab === "search" && <SearchPage onOpen={setViewing} />}
        {tab === "recent" && <RecentPage onOpen={setViewing} />}
        {tab === "upload" && <UploadPage />}
        {tab === "status" && <StatusPage onOpen={setViewing} />}
      </main>
      {viewing && <Viewer image={viewing} onClose={() => setViewing(null)} />}
    </div>
  );
}

function formatDate(iso: string | null) {
  if (!iso) return "";
  return iso.slice(0, 16).replace("T", " ");
}

function Grid({ images, onOpen }: { images: Image[]; onOpen: (im: Image) => void }) {
  return (
    <div className="grid">
      {images.map((im) => (
        <button key={im.id} className="cell" onClick={() => onOpen(im)} title={im.original_name}>
          {im.thumbnail_url ? (
            <img src={im.thumbnail_url} loading="lazy" alt="" />
          ) : (
            <span className="placeholder">{im.status === "failed" ? "失敗" : "処理中"}</span>
          )}
        </button>
      ))}
    </div>
  );
}

function SearchPage({ onOpen }: { onOpen: (im: Image) => void }) {
  const [q, setQ] = useState("");
  const [results, setResults] = useState<Image[] | null>(null);
  const [info, setInfo] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const run = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!q.trim()) return;
    setBusy(true);
    setError("");
    try {
      const res = await api.search(q.trim());
      setResults(res.results);
      setInfo(res.indexed ? `${res.results.length} 件 / ${res.took_ms} ms` : "まだインデックスがありません");
    } catch (err) {
      setError(String((err as Error).message));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section>
      <form className="search" onSubmit={run}>
        <input
          type="search"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="例: 沖縄の海で撮った夕焼け"
          enterKeyHint="search"
          autoFocus
        />
        <button disabled={busy}>{busy ? "検索中…" : "検索"}</button>
      </form>
      {error && <p className="error">{error}</p>}
      {info && <p className="muted">{info}</p>}
      {results && <Grid images={results} onOpen={onOpen} />}
    </section>
  );
}

function RecentPage({ onOpen }: { onOpen: (im: Image) => void }) {
  const [images, setImages] = useState<Image[]>([]);
  const [done, setDone] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async (before?: string) => {
    try {
      const res = await api.list({ before });
      setImages((prev) => (before ? [...prev, ...res.images] : res.images));
      setDone(res.images.length === 0);
    } catch (err) {
      setError(String((err as Error).message));
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  return (
    <section>
      {error && <p className="error">{error}</p>}
      <Grid images={images} onOpen={onOpen} />
      {!done && images.length > 0 && (
        <button className="more" onClick={() => load(images[images.length - 1].created_at)}>
          さらに表示
        </button>
      )}
    </section>
  );
}

function UploadPage() {
  const input = useRef<HTMLInputElement>(null);
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null);
  const [results, setResults] = useState<UploadResult[]>([]);

  const upload = async (files: File[]) => {
    setResults([]);
    setProgress({ done: 0, total: files.length });
    const all: UploadResult[] = [];
    // 4枚ずつ送る（1回のリクエストを小さくして、途中で切れても送り直しやすくする）
    for (let i = 0; i < files.length; i += 4) {
      const batch = files.slice(i, i + 4);
      try {
        const res = await api.upload(batch);
        all.push(...res.results);
      } catch (err) {
        all.push(...batch.map((f) => ({ name: f.name, result: "error" as const, error: String((err as Error).message) })));
      }
      setProgress({ done: Math.min(i + 4, files.length), total: files.length });
      setResults([...all]);
    }
  };

  const count = (r: UploadResult["result"]) => results.filter((x) => x.result === r).length;
  return (
    <section>
      <p className="muted">送る前に、アップロードしない写真（本人確認書類など）が含まれていないか確認してください。</p>
      <input
        ref={input}
        type="file"
        accept="image/*,.heic,.heif"
        multiple
        onChange={(e) => e.target.files && upload(Array.from(e.target.files))}
      />
      {progress && (
        <p>
          {progress.done}/{progress.total} 枚　新規 {count("new")} / 重複 {count("duplicate")} / 失敗 {count("error")}
        </p>
      )}
      <ul className="errors">
        {results
          .filter((r) => r.result === "error")
          .map((r, i) => (
            <li key={i}>
              {r.name}: {r.error}
            </li>
          ))}
      </ul>
    </section>
  );
}

const STATUS_LABELS: Record<string, string> = {
  received: "サムネイル待ち",
  thumbnailed: "インデックス待ち",
  indexed: "検索できる",
  failed: "失敗",
};

function StatusPage({ onOpen }: { onOpen: (im: Image) => void }) {
  const [status, setStatus] = useState<Status | null>(null);
  const [failed, setFailed] = useState<Image[]>([]);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const [s, f] = await Promise.all([api.status(), api.list({ status: "failed", limit: 200 })]);
      setStatus(s);
      setFailed(f.images);
    } catch (err) {
      setError(String((err as Error).message));
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const retry = async (id: string) => {
    await api.retry(id);
    load();
  };

  return (
    <section>
      {error && <p className="error">{error}</p>}
      {status && (
        <table className="status">
          <tbody>
            {Object.entries(status.counts).map(([k, n]) => (
              <tr key={k}>
                <th>{STATUS_LABELS[k] ?? k}</th>
                <td>{n.toLocaleString()}</td>
              </tr>
            ))}
            <tr>
              <th>合計</th>
              <td>{status.total.toLocaleString()}</td>
            </tr>
          </tbody>
        </table>
      )}
      <button className="more" onClick={load}>
        更新
      </button>
      {failed.length > 0 && (
        <>
          <h2>失敗した画像</h2>
          <ul className="failed">
            {failed.map((im) => (
              <li key={im.id}>
                <button className="link" onClick={() => onOpen(im)}>
                  {im.original_name}
                </button>
                <span className="muted">
                  {im.failed_stage === "thumbnail" ? "サムネイル" : "インデックス"}: {im.last_error}
                </span>
                <button onClick={() => retry(im.id)}>再試行</button>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

function Viewer({ image, onClose }: { image: Image; onClose: () => void }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="viewer" onClick={onClose}>
      <div className="viewer-body" onClick={(e) => e.stopPropagation()}>
        {image.preview_url ? <img src={image.preview_url} alt="" /> : <p>プレビューはまだありません</p>}
        <div className="viewer-meta">
          <span>{image.original_name}</span>
          <span>{formatDate(image.taken_at)}</span>
          {image.score !== undefined && <span className="muted">score {image.score}</span>}
          <a href={image.original_url} target="_blank" rel="noreferrer">
            原本
          </a>
          <button onClick={onClose}>閉じる</button>
        </div>
      </div>
    </div>
  );
}
