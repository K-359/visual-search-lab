import { useCallback, useEffect, useRef, useState } from "react";
import { api, type CoverCandidates, type FaceCluster, type Image, type Person } from "./api";
import { Icon } from "./icons";
import { Grid, PageTitle, type OnOpen } from "./parts";
import { pageScroller, scrollPageTop } from "./scroller";

// ピープル（ADR 0025）。一覧 → 名前のない顔のまとまりに名前を付ける／名前を付けた人の写真を見る
// 今どこを見ているかは App が持つ（ピープルのタブをもう一度押したら一覧へ戻すため）
export type PeopleView = { kind: "list" } | { kind: "cluster"; cluster: FaceCluster } | { kind: "person"; id: number };
export const PEOPLE_LIST: PeopleView = { kind: "list" };

type PeoplePageProps = { view: PeopleView; onView: (v: PeopleView) => void; onOpen: OnOpen };

export function PeoplePage({ view, onView, onOpen }: PeoplePageProps) {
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

  // 名前を保存している間にタブで一覧などへ移ったら、保存が終わっても人のページへ引き戻さない
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const go = (v: PeopleView) => {
    if (!alive.current) return;
    onView(v);
    scrollPageTop();
  };

  if (view.kind === "cluster") {
    return (
      <ClusterPage
        cluster={view.cluster}
        names={(people ?? []).map((p) => p.name)}
        onBack={() => go(PEOPLE_LIST)}
        onNamed={(id) => go({ kind: "person", id })}
      />
    );
  }
  if (view.kind === "person") {
    return <PersonPage id={view.id} onOpen={onOpen} onBack={() => go(PEOPLE_LIST)} />;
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

// 子どもの代表写真は、見栄えを採点せずに選ぶ（ADR 0028）
function ChildCheck({ checked, onChange, disabled }: { checked: boolean; onChange: (v: boolean) => void; disabled?: boolean }) {
  return (
    <label className="child-check">
      <input type="checkbox" checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
      <span>
        子ども
        <small>代表写真を、見栄えではなく笑顔とはっきり写っていることで選びます</small>
      </span>
    </label>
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
  const [isChild, setIsChild] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    api
      .clusterFaces(cluster.cluster)
      .then((res) => setFaces(res.faces))
      .catch((err) => setError(`読み込めませんでした（${(err as Error).message}）`));
  }, [cluster.cluster]);

  const exists = names.includes(name.trim());
  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    setError("");
    try {
      const res = await api.namePerson(cluster.cluster, name.trim(), isChild && !exists);
      onNamed(res.id);
    } catch (err) {
      setError(`名前を付けられませんでした（${(err as Error).message}）`);
      setBusy(false);
    }
  };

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
      {!exists && <ChildCheck checked={isChild} onChange={setIsChild} />}
      <p className="note">
        {exists
          ? `「${name.trim()}」の顔として足します。`
          : "別の人の顔が多く混ざっているときは、名前を付けずに戻ってください。"}
      </p>
    </section>
  );
}

// 名前を付けた人の写真（写真の日付の新しい順）。名前を変える・顔を確かめて外す・名前を消す
function PersonPage({ id, onOpen, onBack }: { id: number; onOpen: OnOpen; onBack: () => void }) {
  const [personId, setPersonId] = useState(id); // まとめたら、まとめた先の人になる
  const [name, setName] = useState("");
  const [images, setImages] = useState<Image[]>([]);
  const [total, setTotal] = useState<number | null>(null);
  const [next, setNext] = useState<number | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [mode, setMode] = useState<"photos" | "review" | "cover">("photos");
  const sentinel = useRef<HTMLDivElement>(null);

  const load = useCallback(
    async (offset: number) => {
      setLoading(true);
      try {
        const res = await api.personImages(personId, offset);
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
    [personId],
  );

  useEffect(() => {
    if (mode === "photos") load(0);
  }, [load, mode]);

  useEffect(() => {
    const el = sentinel.current;
    if (mode !== "photos" || !el || next == null || loading) return;
    // 中身だけがスクロールするので、その枠を基準にする（画面を基準にすると、枠の外の 800px 先が見えず、早めに読めない）
    const io = new IntersectionObserver((entries) => entries[0].isIntersecting && load(next), { root: pageScroller(), rootMargin: "800px" });
    io.observe(el);
    return () => io.disconnect();
  }, [next, loading, load, mode]);

  const rename = async () => {
    const to = prompt("新しい名前", name)?.trim();
    if (!to || to === name) return;
    setError("");
    try {
      let res = await api.renamePerson(personId, to);
      if (res.conflict) {
        if (!confirm(`「${to}」という人がすでにいます。「${name}」の顔を「${to}」にまとめますか？`)) return;
        res = await api.renamePerson(personId, to, true);
      }
      if (!res.conflict) {
        setName(res.name);
        if (res.id !== personId) {
          setNote(`「${to}」にまとめました`);
          setPersonId(res.id);
        }
      }
    } catch (err) {
      setError(`名前を変えられませんでした（${(err as Error).message}）`);
    }
  };

  const remove = async () => {
    if (!confirm(`「${name}」の名前を消しますか？\n顔は名前のない状態に戻ります。写真は消えません。`)) return;
    try {
      await api.deletePerson(personId);
      onBack();
    } catch (err) {
      setError(`名前を消せませんでした（${(err as Error).message}）`);
    }
  };

  return (
    <section>
      <BackButton onClick={onBack} />
      <div className="person-head">
        <PageTitle sub={total != null ? `${total.toLocaleString()}枚` : undefined}>{name || " "}</PageTitle>
      </div>
      {name && (
        <div className="person-actions">
          <button className="text-button" onClick={rename}>
            名前を変える
          </button>
          <button className="text-button" aria-expanded={mode === "cover"} onClick={() => setMode(mode === "cover" ? "photos" : "cover")}>
            代表写真を変える
          </button>
        </div>
      )}
      {note && <p className="note">{note}</p>}
      {error && <p className="error">{error}</p>}
      <div className="segmented" role="tablist" aria-label="表示">
        <button role="tab" aria-selected={mode === "photos"} className={mode === "photos" ? "on" : ""} onClick={() => setMode("photos")}>
          写真
        </button>
        <button role="tab" aria-selected={mode === "review"} className={mode === "review" ? "on" : ""} onClick={() => setMode("review")}>
          顔を確かめる
        </button>
      </div>
      {mode === "cover" ? (
        <CoverPicker key={personId} personId={personId} />
      ) : mode === "review" ? (
        <FaceReview personId={personId} name={name} onChanged={() => setNote("")} />
      ) : (
        <>
          <Grid images={images} onOpen={onOpen} />
          <div ref={sentinel} className="sentinel">
            {loading && <span className="spinner" aria-label="読み込み中" />}
          </div>
          {name && next == null && !loading && (
            <button className="row-button danger-text plain-danger" onClick={remove}>
              名前を消す
            </button>
          )}
        </>
      )}
    </section>
  );
}

// 代表写真を変える（ADR 0028）。写りの良い順に並べ、押した顔をすぐに代表にする
function CoverPicker({ personId }: { personId: number }) {
  const [data, setData] = useState<CoverCandidates | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(
    async (offset: number) => {
      try {
        const res = await api.personCover(personId, offset, offset ? 36 : 12);
        setData((prev) => (offset && prev ? { ...res, faces: [...prev.faces, ...res.faces] } : res));
      } catch (err) {
        setError(`読み込めませんでした（${(err as Error).message}）`);
      }
    },
    [personId],
  );

  useEffect(() => {
    load(0);
  }, [load]);

  const change = async (work: () => Promise<Partial<CoverCandidates>>, done: string) => {
    setBusy(true);
    setError("");
    try {
      const res = await work();
      setData((prev) => prev && { ...prev, ...res });
      setMessage(done);
    } catch (err) {
      setError(`変えられませんでした（${(err as Error).message}）`);
    } finally {
      setBusy(false);
    }
  };

  if (!data) return error ? <p className="error">{error}</p> : <span className="spinner" aria-label="読み込み中" />;
  const current = data.chosen ?? data.auto;
  return (
    <>
      <p className="note" role="status">
        {message || (data.chosen != null ? "代表写真は、自分で選んだものです。" : "代表写真は、自動で選んでいます。変えたい顔を押してください。")}
        {!data.scored && "写りの良さはまだ調べていないので、顔の大きい順に並べています。"}
      </p>
      {error && <p className="error">{error}</p>}
      <div className="faces">
        {data.faces.map((f) => (
          <button
            key={f.id}
            className={`face-choice${f.id === current ? " on" : ""}`}
            aria-pressed={f.id === current}
            aria-label={f.id === current ? "今の代表写真" : "この顔を代表写真にする"}
            disabled={busy}
            onClick={() => change(() => api.setCover(personId, f.id), "代表写真を変えました。")}
          >
            <FaceImage url={f.url} />
            {f.id === data.auto && data.scored && <span className="face-sub">自動の1位</span>}
          </button>
        ))}
      </div>
      {data.next != null && (
        <button className="row-button" onClick={() => load(data.next!)}>
          もっと見る
        </button>
      )}
      {data.chosen != null && (
        <button className="row-button" disabled={busy} onClick={() => change(() => api.setCover(personId, null), "自動に戻しました。")}>
          自動に戻す
        </button>
      )}
      <ChildCheck
        checked={data.is_child}
        disabled={busy}
        onChange={(v) =>
          change(async () => {
            await api.setChild(personId, v);
            return api.personCover(personId); // 並びは、採点し直すまで顔の大きい順になる
          }, v ? "「子ども」にしました。" : "「子ども」を外しました。")
        }
      />
    </>
  );
}

// その人に結び付いた顔を並べ、違う人の顔を選んで外す。自動で結び付けた顔・小さい顔が先に並ぶ
function FaceReview({ personId, name, onChanged }: { personId: number; name: string; onChanged: () => void }) {
  const [faces, setFaces] = useState<{ id: number; url: string; auto: boolean }[]>([]);
  const [total, setTotal] = useState(0);
  const [next, setNext] = useState<number | null>(null);
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(
    async (offset: number) => {
      try {
        const res = await api.personFaces(personId, offset);
        setFaces((prev) => (offset ? [...prev, ...res.faces] : res.faces));
        setTotal(res.total);
        setNext(res.next);
      } catch (err) {
        setError(`読み込めませんでした（${(err as Error).message}）`);
      }
    },
    [personId],
  );

  useEffect(() => {
    load(0);
  }, [load]);

  const toggle = (faceId: number) =>
    setPicked((prev) => {
      const s = new Set(prev);
      if (s.has(faceId)) s.delete(faceId);
      else s.add(faceId);
      return s;
    });

  const removePicked = async () => {
    setBusy(true);
    setError("");
    try {
      const res = await api.removeFaces(personId, [...picked]);
      setFaces((prev) => prev.filter((f) => !picked.has(f.id)));
      setTotal((t) => t - res.removed);
      setMessage(`${res.removed}個の顔を「${name}」から外しました`);
      setPicked(new Set());
      onChanged();
    } catch (err) {
      setError(`外せませんでした（${(err as Error).message}）`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <p className="note">
        {message || `違う人の顔を選んで外してください（全部で ${total.toLocaleString()}個）。外した顔は、あとから自動でこの人に戻りません。`}
      </p>
      {error && <p className="error">{error}</p>}
      {picked.size > 0 && (
        <div className="pick-bar glass">
          <span>{picked.size}個を選んでいます</span>
          <button className="name-save" onClick={removePicked} disabled={busy}>
            {busy ? "外しています…" : "この人ではない"}
          </button>
        </div>
      )}
      <div className="faces small">
        {faces.map((f) => (
          <button
            key={f.id}
            className={`face-pick${picked.has(f.id) ? " picked" : ""}`}
            onClick={() => toggle(f.id)}
            aria-pressed={picked.has(f.id)}
            aria-label={f.auto ? "自動で結び付けた顔" : "顔"}
          >
            <FaceImage url={f.url} />
            {picked.has(f.id) && (
              <span className="face-check" aria-hidden="true">
                <Icon name="close" size={14} />
              </span>
            )}
          </button>
        ))}
      </div>
      {next != null && (
        <button className="row-button" onClick={() => load(next)}>
          もっと見る
        </button>
      )}
    </>
  );
}
