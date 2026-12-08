import type { ReactNode } from "react";
import type { Image } from "./api";
import { Icon } from "./icons";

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

// 絞り込みの札。札には選んだ値だけを出し（幅を取らない）、押すと透明な select の一覧が開く。
// select をそのまま見せると、いちばん長い選択肢（「2024年（14,802枚）」など）の幅になってしまう
export function FilterSelect({
  on,
  label,
  value,
  onChange,
  ariaLabel,
  children,
}: {
  on: boolean;
  label: string;
  value: string | number;
  onChange: (value: string) => void;
  ariaLabel: string;
  children: ReactNode;
}) {
  return (
    <label className={`filter glass${on ? " on" : ""}`}>
      <span className="filter-label">{label}</span>
      <Icon name="down" size={16} />
      <select value={value} onChange={(e) => onChange(e.target.value)} aria-label={ariaLabel}>
        {children}
      </select>
    </label>
  );
}
