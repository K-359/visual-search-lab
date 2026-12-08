import type { Image } from "./api";

export type OnOpen = (images: Image[], index: number) => void;

export function PageTitle({ children, sub }: { children: string; sub?: string }) {
  return (
    <header className="page-head">
      <h1>{children}</h1>
      {sub && <p className="page-sub">{sub}</p>}
    </header>
  );
}

export function Grid({ images, onOpen }: { images: Image[]; onOpen: OnOpen }) {
  return (
    <div className="grid">
      {images.map((im, i) => (
        <button key={im.id} className="cell" onClick={() => onOpen(images, i)} aria-label={im.original_name}>
          {im.thumbnail_url ? (
            <img src={im.thumbnail_url} loading="lazy" alt="" draggable={false} />
          ) : (
            <span className="placeholder">{im.status === "failed" ? "失敗" : "処理中"}</span>
          )}
        </button>
      ))}
    </div>
  );
}
