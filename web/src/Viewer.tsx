import { useCallback, useEffect, useRef, useState } from "react";
import type { Image } from "./api";
import { Icon } from "./icons";
import { pageZoomed } from "./scroller";

function formatTaken(iso: string | null) {
  if (!iso) return "撮影日時なし";
  const d = new Date(iso);
  return `${d.getFullYear()}年${d.getMonth() + 1}月${d.getDate()}日 ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

// 写真を全画面で見る。左右のスワイプで前後に移り、下にスワイプで閉じる
export function Viewer({
  images,
  index,
  onMove,
  onClose,
  onSimilar,
}: {
  images: Image[];
  index: number;
  onMove: (index: number) => void;
  onClose: () => void;
  onSimilar: (image: Image) => void;
}) {
  const image = images[index];
  const [dragY, setDragY] = useState(0);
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
    document.body.classList.add("no-scroll");
    return () => {
      window.removeEventListener("keydown", onKey);
      document.body.classList.remove("no-scroll");
    };
  }, [onClose, go]);

  // 前後のプレビューを先に読んでおき、スワイプしたらすぐ出るようにする
  useEffect(() => {
    for (const im of [images[index - 1], images[index + 1]]) {
      if (im?.preview_url) new window.Image().src = im.preview_url;
    }
  }, [images, index]);

  // 横に50px以上（縦の1.5倍より大きく）動かしたら前後へ、下に100px以上動かしたら閉じる。
  // 2本指で拡大するときと、拡大した写真の中を動かすときは、どちらもしない
  const touch = useRef<{ x: number; y: number } | null>(null);
  const cancelTouch = () => {
    touch.current = null;
    setDragY(0);
  };
  const onTouchStart = (e: React.TouchEvent) => {
    if (e.touches.length !== 1 || pageZoomed()) return cancelTouch();
    touch.current = { x: e.touches[0].clientX, y: e.touches[0].clientY };
  };
  const onTouchMove = (e: React.TouchEvent) => {
    const start = touch.current;
    if (!start || e.touches.length !== 1) return;
    const dx = e.touches[0].clientX - start.x;
    const dy = e.touches[0].clientY - start.y;
    if (dy > 0 && dy > Math.abs(dx)) setDragY(dy);
  };
  const onTouchEnd = (e: React.TouchEvent) => {
    const start = touch.current;
    touch.current = null;
    setDragY(0);
    if (!start || e.touches.length > 0) return;
    const t = e.changedTouches[0];
    const dx = t.clientX - start.x;
    const dy = t.clientY - start.y;
    if (dy > 100 && dy > Math.abs(dx)) onClose();
    else if (Math.abs(dx) > 50 && Math.abs(dx) > Math.abs(dy) * 1.5) go(dx < 0 ? 1 : -1);
  };

  return (
    <div
      className="viewer"
      role="dialog"
      aria-label="写真"
      style={{ "--drag": dragY } as React.CSSProperties}
      onTouchStart={onTouchStart}
      onTouchMove={onTouchMove}
      onTouchEnd={onTouchEnd}
      onTouchCancel={cancelTouch}
    >
      <div className="viewer-top">
        <button className="glass round" onClick={onClose} aria-label="閉じる">
          <Icon name="close" size={20} />
        </button>
        <span className="glass viewer-count">
          {index + 1} / {images.length}
        </span>
        <span className="viewer-actions">
          {image.status === "indexed" && (
            <button className="glass round" onClick={() => onSimilar(image)} aria-label="似た写真を探す">
              <Icon name="similar" size={20} />
            </button>
          )}
          <a className="glass round" href={image.original_url} target="_blank" rel="noreferrer" aria-label="原本を開く">
            <Icon name="original" size={20} />
          </a>
        </span>
      </div>
      <div className="viewer-stage">
        {image.preview_url ? (
          <img key={image.id} src={image.preview_url} alt="" draggable={false} />
        ) : (
          <p className="viewer-empty">プレビューはまだできていません</p>
        )}
      </div>
      <div className="viewer-bottom">
        <button className="glass round wide-only" onClick={() => go(-1)} disabled={index === 0} aria-label="前の写真">
          <Icon name="prev" size={20} />
        </button>
        <div className="glass viewer-info">
          <span>
            {formatTaken(image.taken_at)}
            {image.place && `・${image.place}`}
          </span>
          <span className="viewer-name">{image.original_name}</span>
        </div>
        <button
          className="glass round wide-only"
          onClick={() => go(1)}
          disabled={index === images.length - 1}
          aria-label="次の写真"
        >
          <Icon name="next" size={20} />
        </button>
      </div>
    </div>
  );
}
