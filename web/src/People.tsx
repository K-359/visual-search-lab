import { useCallback, useEffect, useRef, useState } from "react";
import { api, type FaceCluster, type Image, type Person } from "./api";
import { Icon } from "./icons";
import { Grid, PageTitle, type OnOpen } from "./parts";

// ピープル（ADR 0025）。一覧 → 名前のない顔のまとまりに名前を付ける／名前を付けた人の写真を見る
type View = { kind: "list" } | { kind: "cluster"; cluster: FaceCluster } | { kind: "person"; id: number };

export function PeoplePage({ onOpen }: { onOpen: OnOpen }) {
  const [view, setView] = useState<View>({ kind: "list" });
  const [people, setPeople] = useState<Person[] | null>(null);
  const [clusters, setClusters] = useState<FaceCluster[]>([]);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const res = await api.people();
      setPeople(res.people);
      setClusters(res.clusters);
      setError("");
    } catch (err) {
      setError(`読み込めませんでした（${(err as Error).message}）`);
    }
  }, []);

  useEffect(() => {
    if (view.kind === "list") load();
  }, [view, load]);

  const go = (v: View) => {
    setView(v);
    window.scrollTo({ top: 0 });
  };

  if (view.kind === "cluster") {
    return (
      <ClusterPage
        cluster={view.cluster}
        names={(people ?? []).map((p) => p.name)}
        onBack={() => go({ kind: "list" })}
        onNamed={(id) => go({ kind: "person", id })}
      />
    );
  }
  if (view.kind === "person") {
    return <PersonPage id={view.id} onOpen={onOpen} onBack={() => go({ kind: "list" })} />;
  }

  return (
    <section>
      <PageTitle sub={people && people.length > 0 ? `名前を付けた人 ${people.length}人` : undefined}>ピープル</PageTitle>
      {error && <p className="error">{error}</p>}
      {people && people.length > 0 && (
        <div className="faces">
          {people.map((p) => (
            <button key={p.id} className="face-item" onClick={() => go({ kind: "person", id: p.id })}>
              <FaceImage url={p.cover_url} />
              <span className="face-name">{p.name}</span>
              <span className="face-sub">{(p.photos ?? 0).toLocaleString()}枚</span>
            </button>
          ))}
        </div>
      )}
      {clusters.length > 0 && (
        <>
          <p className="group-label">名前のない顔</p>
          <p className="note">同じ人と思われる顔をまとめました。押して名前を付けると、その人の写真を見られます。</p>
          <div className="faces">
            {clusters.map((c) => (
              <button key={c.cluster} className="face-item" onClick={() => go({ kind: "cluster", cluster: c })}>
                <FaceImage url={c.cover_url} />
                <span className="face-sub">{c.photos.toLocaleString()}枚</span>
              </button>
            ))}
          </div>
        </>
      )}
      {people && people.length === 0 && clusters.length === 0 && !error && (
        <p className="empty">顔をまだまとめていません。写真の顔を調べ終わると、ここに同じ人の顔のまとまりが並びます。</p>
      )}
    </section>
  );
}

function FaceImage({ url, size }: { url: string | null; size?: number }) {
  return (
    <span className="face" style={size ? { width: size, height: size } : undefined}>
      {url && <img src={url} loading="lazy" alt="" draggable={false} />}
    </span>
  );
}

function BackButton({ onClick }: { onClick: () => void }) {
  return (
    <button className="back-button" onClick={onClick}>
      <Icon name="back" size={20} />
      ピープル
    </button>
  );
}

// 名前のない顔のまとまり。顔を見て同じ人か確かめてから名前を付ける
function ClusterPage({
  cluster,
  names,
  onBack,
  onNamed,
}: {
  cluster: FaceCluster;
  names: string[];
  onBack: () => void;
  onNamed: (personId: number) => void;
}) {
  const [faces, setFaces] = useState<{ id: number; url: string }[] | null>(null);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    api
      .clusterFaces(cluster.cluster)
      .then((res) => setFaces(res.faces))
      .catch((err) => setError(`読み込めませんでした（${(err as Error).message}）`));
  }, [cluster.cluster]);

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    setError("");
    try {
      const res = await api.namePerson(cluster.cluster, name.trim());
      onNamed(res.id);
    } catch (err) {
      setError(`名前を付けられませんでした（${(err as Error).message}）`);
      setBusy(false);
    }
  };

  const exists = names.includes(name.trim());
  return (
    <section>
      <BackButton onClick={onBack} />
      <PageTitle sub={`${cluster.photos.toLocaleString()}枚の写真に写っている顔`}>名前のない顔</PageTitle>
      {error && <p className="error">{error}</p>}
      <div className="faces small">
        {faces?.map((f) => <FaceImage key={f.id} url={f.url} />)}
        {!faces && !error && <span className="spinner" aria-label="読み込み中" />}
      </div>
      {cluster.faces > (faces?.length ?? 0) && faces && (
        <p className="note">顔の大きい {faces.length} 個を出しています（全部で {cluster.faces.toLocaleString()} 個）。</p>
      )}
      <form className="name-form" onSubmit={save}>
        <input
          className="name-input"
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="名前"
          maxLength={50}
          list="people-names"
          enterKeyHint="done"
          aria-label="この人の名前"
        />
        <datalist id="people-names">
          {names.map((n) => (
            <option key={n} value={n} />
          ))}
        </datalist>
        <button className="name-save" disabled={busy || !name.trim()}>
          {busy ? "付けています…" : exists ? "この人に足す" : "名前を付ける"}
        </button>
      </form>
      <p className="note">
        {exists
          ? `「${name.trim()}」の顔として足します。`
          : "別の人の顔が多く混ざっているときは、名前を付けずに戻ってください。"}
      </p>
    </section>
  );
}

// 名前を付けた人の写真（写真の日付の新しい順）
function PersonPage({ id, onOpen, onBack }: { id: number; onOpen: OnOpen; onBack: () => void }) {
  const [name, setName] = useState("");
  const [images, setImages] = useState<Image[]>([]);
  const [total, setTotal] = useState<number | null>(null);
  const [next, setNext] = useState<number | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const sentinel = useRef<HTMLDivElement>(null);

  const load = useCallback(
    async (offset: number) => {
      setLoading(true);
      try {
        const res = await api.personImages(id, offset);
        setName(res.person.name);
        setTotal(res.total);
        setImages((prev) => (offset ? [...prev, ...res.images] : res.images));
        setNext(res.next);
      } catch (err) {
        setError(`読み込めませんでした（${(err as Error).message}）`);
      } finally {
        setLoading(false);
      }
    },
    [id],
  );

  useEffect(() => {
    load(0);
  }, [load]);

  useEffect(() => {
    const el = sentinel.current;
    if (!el || next == null || loading) return;
    const io = new IntersectionObserver((entries) => entries[0].isIntersecting && load(next), { rootMargin: "800px" });
    io.observe(el);
    return () => io.disconnect();
  }, [next, loading, load]);

  const rename = async () => {
    const to = prompt("新しい名前", name)?.trim();
    if (!to || to === name) return;
    try {
      setName((await api.renamePerson(id, to)).name);
    } catch (err) {
      setError(`名前を変えられませんでした（${(err as Error).message}）`);
    }
  };

  return (
    <section>
      <BackButton onClick={onBack} />
      <div className="person-head">
        <PageTitle sub={total != null ? `${total.toLocaleString()}枚` : undefined}>{name || " "}</PageTitle>
        {name && (
          <button className="text-button" onClick={rename}>
            名前を変える
          </button>
        )}
      </div>
      {error && <p className="error">{error}</p>}
      <Grid images={images} onOpen={onOpen} />
      <div ref={sentinel} className="sentinel">
        {loading && <span className="spinner" aria-label="読み込み中" />}
      </div>
    </section>
  );
}
