import { useCallback, useEffect, useRef, useState } from "react";
import { api, type Cursor, type Image, type UploadResult } from "./api";
import { formatEta, useProcessing, type Processing } from "./processing";

type Tab = "search" | "photos" | "upload" | "status";
const TABS: [Tab, string][] = [
  ["search", "検索"],
  ["photos", "写真"],
  ["upload", "追加"],
  ["status", "状況"],
];

// 写真を開いたときの、前後に移れる一覧と、今の位置
type Viewing = { images: Image[]; index: number };
type OnOpen = (images: Image[], index: number) => void;

export default function App() {
  const [tab, setTab] = useState<Tab>("search");
  const [viewing, setViewing] = useState<Viewing | null>(null);
  const open: OnOpen = useCallback((images, index) => setViewing({ images, index }), []);
  const processing = useProcessing();
  return (
    <div className="app">
      <header className="header">
        <nav className="tabs">
          {TABS.map(([t, label]) => (
            <button key={t} className={t === tab ? "on" : ""} onClick={() => setTab(t)}>
              {label}
            </button>
          ))}
        </nav>
        <ProcessingBanner p={processing} />
      </header>
      <main>
        {tab === "search" && <SearchPage onOpen={open} />}
        {tab === "photos" && <PhotosPage onOpen={open} />}
        {tab === "upload" && <UploadPage onUploaded={processing.refresh} />}
        {tab === "status" && <StatusPage onOpen={open} processing={processing} />}
      </main>
      {viewing && (
        <Viewer
          images={viewing.images}
          index={viewing.index}
          onMove={(index) => setViewing({ ...viewing, index })}
          onClose={() => setViewing(null)}
        />
      )}
    </div>
  );
}

// 写真の処理（サムネイル・インデックス）の進み具合。処理中はどのタブでも出す
function ProcessingBanner({ p }: { p: Processing }) {
  if (p.pending > 0) {
    return (
      <div className="banner">
        <div>
          写真を処理しています　残り {p.pending.toLocaleString()} 枚
          {p.etaSec != null && `（あと${formatEta(p.etaSec)}）`}
        </div>
        <progress max={p.peak} value={Math.max(0, p.peak - p.pending)} />
        <div className="muted">終わるまで検索に出ない写真があります。処理中はサーバーを停止できません。</div>
      </div>
    );
  }
  if (p.finished) {
    return (
      <div className="banner done">
        <span>
          処理が終わりました。追加した写真を検索できます
          {p.finished.failed > 0 && `（${p.finished.failed} 枚は失敗しました。「状況」のタブで再試行できます）`}
        </span>
        <button onClick={p.dismiss}>閉じる</button>
      </div>
    );
  }
  return null;
}

function formatDate(iso: string | null) {
  if (!iso) return "";
  return iso.slice(0, 16).replace("T", " ");
}

function Grid({ images, onOpen }: { images: Image[]; onOpen: OnOpen }) {
  return (
    <div className="grid">
      {images.map((im, i) => (
        <button key={im.id} className="cell" onClick={() => onOpen(images, i)} title={im.original_name}>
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

function SearchPage({ onOpen }: { onOpen: OnOpen }) {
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

// 撮影日時、なければ写真アプリの日付、それもなければアップロードした日時の新しい順（API の order=taken）
function PhotosPage({ onOpen }: { onOpen: OnOpen }) {
  const [images, setImages] = useState<Image[]>([]);
  const [next, setNext] = useState<Cursor | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async (cursor?: Cursor) => {
    try {
      const res = await api.list({ order: "taken", cursor });
      setImages((prev) => (cursor ? [...prev, ...res.images] : res.images));
      setNext(res.next);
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
      {next && (
        <button className="more" onClick={() => load(next)}>
          さらに表示
        </button>
      )}
    </section>
  );
}

function UploadPage({ onUploaded }: { onUploaded: () => void }) {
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
      onUploaded(); // 処理の進み具合を出し始める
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

function StatusPage({ onOpen, processing }: { onOpen: OnOpen; processing: Processing }) {
  const { status, pending, refresh } = processing;
  const [failed, setFailed] = useState<Image[]>([]);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    refresh();
    try {
      setFailed((await api.list({ status: "failed", limit: 200 })).images);
    } catch (err) {
      setError(String((err as Error).message));
    }
  }, [refresh]);

  useEffect(() => {
    load();
  }, [load]);

  const retry = async (id: string) => {
    await api.retry(id);
    load();
  };

  const [stopping, setStopping] = useState(false);
  const [stopMessage, setStopMessage] = useState("");
  const stop = async () => {
    if (!confirm("サーバー（CPU機）を停止しますか？\n次に使うときは、iPhone のショートカットで起動します。")) return;
    setStopping(true);
    setStopMessage("");
    try {
      setStopMessage((await api.stop()).message);
    } catch (err) {
      setStopMessage(String((err as Error).message));
    } finally {
      setStopping(false);
    }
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
            {failed.map((im, i) => (
              <li key={im.id}>
                <button className="link" onClick={() => onOpen(failed, i)}>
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
      <h2>サーバー</h2>
      <p className="muted">使い終わったら停止できます。停止しなくても、30分使わなければ自動で止まります。</p>
      {/* 処理中は CPU機も停止を断る（ADR 0021）。押す前に分かるようにする */}
      <button className="danger" onClick={stop} disabled={stopping || pending > 0}>
        {stopping ? "確認中…" : "サーバーを停止"}
      </button>
      {pending > 0 && <p className="muted">写真の処理中は停止できません（残り {pending.toLocaleString()} 枚）。</p>}
      {stopMessage && <p className="muted">{stopMessage}</p>}
    </section>
  );
}

function Viewer({
  images,
  index,
  onMove,
  onClose,
}: {
  images: Image[];
  index: number;
  onMove: (index: number) => void;
  onClose: () => void;
}) {
  const image = images[index];
  const go = useCallback(
    (step: number) => {
      const next = index + step;
      if (next >= 0 && next < images.length) onMove(next);
    },
    [index, images.length, onMove],
  );

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      if (e.key === "ArrowLeft") go(-1);
      if (e.key === "ArrowRight") go(1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose, go]);

  // 前後のプレビューを先に読んでおき、スワイプしたらすぐ出るようにする
  useEffect(() => {
    for (const im of [images[index - 1], images[index + 1]]) {
      if (im?.preview_url) new window.Image().src = im.preview_url;
    }
  }, [images, index]);

  // 横に50px以上、縦の動きより大きくスワイプしたら前後に移る
  const touch = useRef<{ x: number; y: number } | null>(null);
  const onTouchStart = (e: React.TouchEvent) => {
    const t = e.touches[0];
    touch.current = { x: t.clientX, y: t.clientY };
  };
  const onTouchEnd = (e: React.TouchEvent) => {
    const start = touch.current;
    touch.current = null;
    if (!start || e.touches.length > 0) return;
    const t = e.changedTouches[0];
    const dx = t.clientX - start.x;
    const dy = t.clientY - start.y;
    if (Math.abs(dx) > 50 && Math.abs(dx) > Math.abs(dy) * 1.5) go(dx < 0 ? 1 : -1);
  };

  return (
    <div className="viewer" onClick={onClose}>
      <div
        className="viewer-body"
        onClick={(e) => e.stopPropagation()}
        onTouchStart={onTouchStart}
        onTouchEnd={onTouchEnd}
      >
        {image.preview_url ? (
          <img key={image.id} src={image.preview_url} alt="" />
        ) : (
          <p>プレビューはまだありません</p>
        )}
        <div className="viewer-meta">
          <button onClick={() => go(-1)} disabled={index === 0} aria-label="前の写真">
            ‹
          </button>
          <span className="muted">
            {index + 1} / {images.length}
          </span>
          <button onClick={() => go(1)} disabled={index === images.length - 1} aria-label="次の写真">
            ›
          </button>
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
