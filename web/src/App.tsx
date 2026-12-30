import { useCallback, useEffect, useRef, useState } from "react";
import {
  api,
  NO_FILTERS,
  type Cursor,
  type Filters,
  type Image,
  type Person,
  type PlaceHit,
  type SearchResult,
  type UploadResult,
  type YearCount,
} from "./api";
import { Icon, type IconName } from "./icons";
import { FilterSelect, Grid, PageTitle, type OnOpen } from "./parts";
import { useGlassPill } from "./glassPill";
import { pageScroller, scrollPageTop, useStatusBarTap } from "./scroller";
import { PEOPLE_LIST, PeoplePage, type PeopleView } from "./People";
import { formatEta, useProcessing, type Processing } from "./processing";
import { Viewer } from "./Viewer";

type Tab = "search" | "photos" | "people" | "upload" | "status";
const TABS: { id: Tab; label: string; icon: IconName }[] = [
  { id: "search", label: "検索", icon: "search" },
  { id: "photos", label: "写真", icon: "photos" },
  { id: "people", label: "ピープル", icon: "people" },
  { id: "upload", label: "追加", icon: "add" },
  { id: "status", label: "状況", icon: "status" },
];

// 検索のタブで送った言葉か、選んだ画像
// noPlace: 言葉の中の地名を場所として読まない（「場所」の札の × で外したとき）
type Asked =
  | { kind: "text"; q: string; n: number; noPlace?: boolean }
  | { kind: "image"; file: File; url: string; n: number };

// 写真を開いたときの、前後に移れる一覧と、今の位置
type Viewing = { images: Image[]; index: number };

export default function App() {
  const [tab, setTab] = useState<Tab>("search");
  const [viewing, setViewing] = useState<Viewing | null>(null);
  const [similarTo, setSimilarTo] = useState<Image | null>(null); // 「似た写真」の元の写真
  const open: OnOpen = useCallback((images, index) => setViewing({ images, index }), []);
  const processing = useProcessing();
  useStatusBarTap();
  const [peopleView, setPeopleView] = useState<PeopleView>(PEOPLE_LIST);
  const [peopleVisit, setPeopleVisit] = useState(0); // 人のページからタブで一覧へ戻るたびに増やし、中身の枠を作り直す
  // 今のタブをもう一度押したら、人のページなどを開いていれば一覧へ、一覧なら先頭へ戻る（iPhone の標準のタブバーと同じ）
  const pick = (t: Tab) => {
    if (t === tab) {
      if (t === "people" && peopleView.kind !== "list") setPeopleVisit((n) => n + 1);
      else scrollPageTop(true);
    }
    setPeopleView(PEOPLE_LIST);
    setTab(t);
  };
  return (
    <>
      {/*
       * 中身の枠はタブごとに作り直す。同じ要素のままだと、iPhone は慣性のスクロールを次のタブに
       * 持ち越し、読み込み中で枠がスクロールできない間に先頭へ戻した位置も効かず、前のタブの位置で出てスクロールできなくなる。
       * 人のページからタブで一覧へ戻るときも、スクロールの途中で押せるので同じように作り直す
       */}
      <main key={tab === "people" ? `people-${peopleVisit}` : tab} className="page">
        {tab === "search" && <SearchPage onOpen={open} similarTo={similarTo} onSimilarClear={() => setSimilarTo(null)} />}
        {tab === "photos" && <PhotosPage onOpen={open} />}
        {tab === "people" && <PeoplePage view={peopleView} onView={setPeopleView} onOpen={open} />}
        {tab === "upload" && <UploadPage onUploaded={processing.refresh} />}
        {tab === "status" && <StatusPage onOpen={open} processing={processing} />}
      </main>
      <ProcessingBanner p={processing} />
      <TabBar tab={tab} onPick={pick} />
      {viewing && (
        <Viewer
          images={viewing.images}
          index={viewing.index}
          onMove={(index) => setViewing({ ...viewing, index })}
          onClose={() => setViewing(null)}
          onSimilar={(image) => {
            setViewing(null);
            setSimilarTo(image);
            setTab("search");
            scrollPageTop();
          }}
        />
      )}
    </>
  );
}

// 画面の下に浮かぶすりガラスのタブバー。選んだタブの後ろに札を敷き、タブを替えると滑って移る。
// 横になぞると札が指について動き、離したタブに替わる（自分の別のアプリのタブバーと同じ。glassPill.ts）
function TabBar({ tab, onPick }: { tab: Tab; onPick: (t: Tab) => void }) {
  const pill = useGlassPill<HTMLElement>({
    items: ".tab",
    selected: ".tab.active",
    dep: tab,
    onPick: (i) => {
      const to = TABS[i]?.id;
      if (!to || to === tab) pill.place(true); // 今のタブで離したら、札を元に戻すだけ
      else onPick(to);
    },
  });
  return (
    <nav ref={pill.box} className="tabbar glass" aria-label="メインメニュー" {...pill.handlers}>
      <span ref={pill.pill} className="tab-pill" aria-hidden="true" />
      {TABS.map((t) => (
        <button
          key={t.id}
          className={`tab${t.id === tab ? " active" : ""}`}
          aria-current={t.id === tab ? "page" : undefined}
          onClick={() => onPick(t.id)}
        >
          <Icon name={t.icon} />
          <span>{t.label}</span>
        </button>
      ))}
    </nav>
  );
}

// 写真の処理（サムネイル・インデックス）の進み具合。処理中はどのタブでも、タブバーの上に出す
function ProcessingBanner({ p }: { p: Processing }) {
  if (p.pending > 0) {
    const done = Math.max(0, p.peak - p.pending);
    return (
      <div className="banner glass" role="status">
        <div className="banner-row">
          <span>写真を処理しています</span>
          <span className="banner-count">
            残り {p.pending.toLocaleString()} 枚{p.etaSec != null && `・あと${formatEta(p.etaSec)}`}
          </span>
        </div>
        <div className="meter" aria-hidden="true">
          <span style={{ width: `${p.peak ? (done / p.peak) * 100 : 0}%` }} />
        </div>
      </div>
    );
  }
  if (p.finished) {
    return (
      <div className="banner glass done" role="status">
        <span>
          処理が終わりました。追加した写真を検索できます
          {p.finished.failed > 0 && `（${p.finished.failed} 枚は失敗。「状況」で再試行できます）`}
        </span>
        <button className="banner-close" onClick={p.dismiss} aria-label="閉じる">
          <Icon name="close" size={18} />
        </button>
      </div>
    );
  }
  return null;
}

function SearchPage({
  onOpen,
  similarTo,
  onSimilarClear,
}: {
  onOpen: OnOpen;
  similarTo: Image | null;
  onSimilarClear: () => void;
}) {
  const [q, setQ] = useState("");
  // 送った言葉か選んだ画像。n は同じものでもう一度送ったときに検索し直すため
  const [asked, setAsked] = useState<Asked | null>(null);
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const [years, setYears] = useState<YearCount[]>([]);
  const [results, setResults] = useState<Image[] | null>(null);
  const [place, setPlace] = useState<PlaceHit | null>(null);
  // 届くまでは null。そのあいだもボタンは出しておき、0人と分かったら消す（後から出てずれないように）
  const [people, setPeople] = useState<Person[] | null>(null);
  const [info, setInfo] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const filtered = filters.year != null || filters.noScreenshots || filters.person != null;

  useEffect(() => {
    api
      .years()
      .then((res) => setYears(res.years))
      .catch(() => setYears([])); // 年の選択肢が出ないだけ
    api
      .people()
      .then((res) => setPeople(res.people))
      .catch(() => setPeople([])); // 人の選択肢が出ないだけ
  }, []);

  // 「似た写真」か送った言葉で探す。絞り込みを変えたときも探し直す
  // 人だけ選んで言葉がないときは、その人の写真を新しい順に並べる
  useEffect(() => {
    if (!similarTo && !asked && filters.person == null) {
      setResults(null); // 人の選択を外したら、最初の画面に戻す
      setInfo("");
      return;
    }
    const isImage = !similarTo && asked?.kind === "image";
    let alive = true;
    setBusy(true);
    setError("");
    const request = similarTo
      ? api.similar(similarTo.id, filters)
      : !asked
        ? api.search("", filters)
        : asked.kind === "image"
          ? api.searchImage(asked.file, filters)
          : api.search(asked.q, filters, asked.noPlace);
    if (isImage) setInfo("画像を調べています。10秒ほどかかります");
    request
      .then((res) => {
        if (!alive) return;
        setResults(res.results);
        setPlace((res as SearchResult).place ?? null); // 似た写真の結果には place がない
        if ("indexed" in res && !res.indexed) setInfo("まだ検索できる写真がありません");
        else if (similarTo) setInfo(`${res.results.length} 件`); // ベクトルを作らないので、ほぼ一瞬で返る
        else if (isImage) setInfo(`${res.results.length} 件・${(res.took_ms / 1000).toFixed(0)} 秒`);
        else if (!asked) setInfo(`${res.results.length} 件（新しい順）`);
        else setInfo(`${res.results.length} 件・${(res.took_ms / 1000).toFixed(1)} 秒`);
      })
      .catch((err) => {
        if (!alive) return;
        const what = similarTo
          ? "似た写真を探せませんでした"
          : isImage
            ? "画像で探せませんでした"
            : "検索できませんでした";
        setInfo("");
        setError(`${what}（${(err as Error).message}）。少し待ってからもう一度試してください`);
      })
      .finally(() => alive && setBusy(false));
    return () => {
      alive = false;
    };
  }, [similarTo, asked, filters]);

  // 写真のビューアーで「似た写真」を押したら、入力欄を空にする
  useEffect(() => {
    if (similarTo) setQ("");
  }, [similarTo]);

  // 選んだ画像のプレビューの URL は、使い終わったら手放す
  const imageUrl = asked?.kind === "image" ? asked.url : null;
  useEffect(() => {
    return () => {
      if (imageUrl) URL.revokeObjectURL(imageUrl);
    };
  }, [imageUrl]);

  const clearSimilar = () => {
    onSimilarClear();
    setAsked(null);
    setResults(null);
    setPlace(null);
    setInfo("");
    setError("");
  };

  const pickImage = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = ""; // 同じ画像をもう一度選んでも change が来るように
    if (!file) return;
    if (similarTo) onSimilarClear();
    setQ("");
    setAsked((prev) => ({ kind: "image", file, url: URL.createObjectURL(file), n: (prev?.n ?? 0) + 1 }));
  };

  const run = (e: React.FormEvent) => {
    e.preventDefault();
    if (!q.trim()) return;
    input.current?.blur(); // キーボードを閉じて結果を見せる
    if (similarTo) onSimilarClear();
    setAsked((prev) => ({ kind: "text", q: q.trim(), n: (prev?.n ?? 0) + 1 }));
  };

  return (
    <section>
      <PageTitle>検索</PageTitle>
      <form className="searchbar glass" onSubmit={run} role="search">
        <Icon name="search" size={20} />
        <input
          ref={input}
          type="search"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="沖縄の海で撮った夕焼け"
          enterKeyHint="search"
          aria-label="写真を言葉で探す"
        />
        {busy && <span className="spinner" aria-label="検索中" />}
        <label className="searchbar-image" aria-label="画像で探す">
          <input type="file" accept="image/*" onChange={pickImage} hidden />
          <Icon name="image" size={22} />
        </label>
      </form>
      <div className="filters" role="group" aria-label="絞り込み">
        <FilterSelect
          on={filters.year != null}
          label={filters.year != null ? `${filters.year}年` : "すべての年"}
          value={filters.year ?? ""}
          onChange={(v) => setFilters({ ...filters, year: v ? Number(v) : null })}
          ariaLabel="写真の年"
        >
          <option value="">すべての年</option>
          {years.map((y) => (
            <option key={y.year} value={y.year}>
              {y.year}年（{y.count.toLocaleString()}枚）
            </option>
          ))}
        </FilterSelect>
        {(people == null || people.length > 0) && (
          <FilterSelect
            on={filters.person != null}
            label={people?.find((p) => p.id === filters.person)?.name ?? "すべての人"}
            value={filters.person ?? ""}
            onChange={(v) => setFilters({ ...filters, person: v ? Number(v) : null })}
            ariaLabel="写っている人"
          >
            <option value="">すべての人</option>
            {(people ?? []).map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </FilterSelect>
        )}
        <button
          type="button"
          className={`filter glass${filters.noScreenshots ? " on" : ""}`}
          aria-pressed={filters.noScreenshots}
          onClick={() => setFilters({ ...filters, noScreenshots: !filters.noScreenshots })}
        >
          スクショを除く
        </button>
      </div>
      {place && !similarTo && asked?.kind === "text" && (
        <div className="place-chip">
          <span>
            場所: <b>{place.name}</b>の写真を先に並べています（{place.count}件）
          </span>
          <button
            className="similar-clear"
            onClick={() => setAsked({ ...asked, noPlace: true })}
            aria-label={`「${place.word}」を場所として読まない`}
          >
            <Icon name="close" size={16} />
          </button>
        </div>
      )}
      {(similarTo || asked?.kind === "image") && (
        <div className="similar-head glass">
          {similarTo ? (
            similarTo.thumbnail_url && <img src={similarTo.thumbnail_url} alt="" />
          ) : (
            <img src={imageUrl!} alt="" />
          )}
          <span>{similarTo ? "この写真に似た写真" : "この画像に似た写真"}</span>
          <button className="similar-clear" onClick={clearSimilar} aria-label="似た写真の表示をやめる">
            <Icon name="close" size={18} />
          </button>
        </div>
      )}
      {error && <p className="error">{error}</p>}
      {info && !error && <p className="note">{info}</p>}
      {results ? (
        results.length > 0 ? (
          <Grid images={results} onOpen={onOpen} />
        ) : (
          <p className="empty">{filtered ? "条件に合う写真がありません。絞り込みを外すと見つかるかもしれません。" : "見つかりませんでした。"}</p>
        )
      ) : (
        <p className="empty">
          撮った写真を、言葉で探せます。場所・物・出来事・色など、思い出せることを入れてください。「人」を選ぶと、ピープルで名前を付けた人が写っている写真だけに絞れます。右の画像のボタンから画像を選ぶか、写真を開いて右上のボタンを押すと、似た写真も探せます。
        </p>
      )}
    </section>
  );
}

// 撮影日時、なければ写真アプリの日付、それもなければアップロードした日時の新しい順（API の order=taken）
function PhotosPage({ onOpen }: { onOpen: OnOpen }) {
  const [images, setImages] = useState<Image[]>([]);
  const [next, setNext] = useState<Cursor | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const sentinel = useRef<HTMLDivElement>(null);

  const load = useCallback(async (cursor?: Cursor) => {
    setLoading(true);
    try {
      const res = await api.list({ order: "taken", cursor, limit: 120 });
      setImages((prev) => (cursor ? [...prev, ...res.images] : res.images));
      setNext(res.next);
    } catch (err) {
      setError(`読み込めませんでした（${(err as Error).message}）`);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  // 一番下が見えてきたら続きを読む
  useEffect(() => {
    const el = sentinel.current;
    if (!el || !next || loading) return;
    // 中身だけがスクロールするので、その枠を基準にする（画面を基準にすると、枠の外の 800px 先が見えず、早めに読めない）
    const io = new IntersectionObserver((entries) => entries[0].isIntersecting && load(next), { root: pageScroller(), rootMargin: "800px" });
    io.observe(el);
    return () => io.disconnect();
  }, [next, loading, load]);

  return (
    <section>
      <PageTitle>写真</PageTitle>
      {error && <p className="error">{error}</p>}
      <Grid images={images} onOpen={onOpen} />
      <div ref={sentinel} className="sentinel">
        {loading && <span className="spinner" aria-label="読み込み中" />}
      </div>
    </section>
  );
}

function UploadPage({ onUploaded }: { onUploaded: () => void }) {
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
  const sending = progress && progress.done < progress.total;
  return (
    <section>
      <PageTitle>追加</PageTitle>
      <div className="group">
        <p className="group-head">写真を選ぶ画面で、先に「オプション」を開く</p>
        <ol className="steps">
          <li>「位置情報」をオンにする</li>
          <li>フォーマットを「現在のフォーマット」にする</li>
        </ol>
        <p className="group-foot">こうすると元の写真のまま送られ、同じ写真は「重複」として飛ばされます。本人確認書類など、送らない写真が入っていないかも確かめてください。</p>
      </div>
      <label className={`primary-button${sending ? " busy" : ""}`}>
        <Icon name="add" size={20} />
        {sending ? "送っています…" : "写真を選ぶ"}
        <input
          type="file"
          accept="image/*,.heic,.heif"
          multiple
          disabled={!!sending}
          onChange={(e) => {
            if (e.target.files?.length) upload(Array.from(e.target.files));
            e.target.value = "";
          }}
        />
      </label>
      {progress && (
        <div className="group">
          <div className="row">
            <span>送った写真</span>
            <span className="row-value">
              {progress.done} / {progress.total}
            </span>
          </div>
          <div className="row">
            <span>新しく追加</span>
            <span className="row-value">{count("new")}</span>
          </div>
          <div className="row">
            <span>重複（追加済み）</span>
            <span className="row-value">{count("duplicate")}</span>
          </div>
          {count("error") > 0 && (
            <div className="row">
              <span className="error-text">失敗</span>
              <span className="row-value error-text">{count("error")}</span>
            </div>
          )}
        </div>
      )}
      {results.some((r) => r.result === "error") && (
        <ul className="group plain">
          {results
            .filter((r) => r.result === "error")
            .map((r, i) => (
              <li key={i} className="row">
                <span>{r.name}</span>
                <span className="row-value error-text">{r.error}</span>
              </li>
            ))}
        </ul>
      )}
    </section>
  );
}

const STATUS_ROWS: { key: Image["status"]; label: string }[] = [
  { key: "indexed", label: "検索できる" },
  { key: "thumbnailed", label: "インデックス待ち" },
  { key: "received", label: "サムネイル待ち" },
  { key: "failed", label: "失敗" },
];

function StatusPage({ onOpen, processing }: { onOpen: OnOpen; processing: Processing }) {
  const { status, pending, refresh } = processing;
  const [failed, setFailed] = useState<Image[]>([]);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    refresh();
    try {
      setFailed((await api.list({ status: "failed", limit: 200 })).images);
    } catch (err) {
      setError(`読み込めませんでした（${(err as Error).message}）`);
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
    if (pending > 0) {
      setStopMessage(`写真の処理中は停止できません（残り ${pending.toLocaleString()} 枚）。終わると自動で止まります`);
      return;
    }
    if (!confirm("サーバーを停止しますか？\n次に使うときは、iPhone のショートカットで起動します。")) return;
    setStopping(true);
    setStopMessage("");
    try {
      setStopMessage((await api.stop()).message);
    } catch (err) {
      setStopMessage(`停止を頼めませんでした（${(err as Error).message}）`);
    } finally {
      setStopping(false);
    }
  };

  return (
    <section>
      <PageTitle sub={status ? `全部で ${status.total.toLocaleString()} 枚` : undefined}>状況</PageTitle>
      {error && <p className="error">{error}</p>}
      <p className="group-label">写真</p>
      <div className="group">
        {STATUS_ROWS.map(({ key, label }) => (
          <div key={key} className="row">
            <span>{label}</span>
            <span className="row-value">{status ? status.counts[key].toLocaleString() : "—"}</span>
          </div>
        ))}
      </div>
      {failed.length > 0 && (
        <>
          <p className="group-label">失敗した写真</p>
          <ul className="group plain">
            {failed.map((im, i) => (
              <li key={im.id} className="row">
                <button className="row-main" onClick={() => onOpen(failed, i)}>
                  <span>{im.original_name}</span>
                  <span className="row-sub">
                    {im.failed_stage === "thumbnail" ? "サムネイル" : "インデックス"}: {im.last_error}
                  </span>
                </button>
                <button className="glass round small" onClick={() => retry(im.id)} aria-label={`${im.original_name} を再試行`}>
                  <Icon name="retry" size={18} />
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
      <p className="group-label">サーバー</p>
      <div className="group">
        <button className="row row-button danger-text" onClick={stop} disabled={stopping} aria-disabled={pending > 0}>
          {stopping ? "確認しています…" : "サーバーを停止"}
        </button>
      </div>
      <p className="group-foot outside">
        {stopMessage || "使い終わったら停止できます。停止しなくても、30分使わなければ自動で止まります。"}
      </p>
    </section>
  );
}
