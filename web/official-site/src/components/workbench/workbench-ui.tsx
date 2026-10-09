import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { motion, useReducedMotion } from "framer-motion";
import { X } from "lucide-react";
import AnimatedBackground from "@/components/ui/animated-tabs";

export function PageIntro({ title, description, actions }: { title: string; description?: string; actions?: ReactNode }) {
  return <header className="wb-page-intro"><div><h1>{title}</h1>{description && <p>{description}</p>}</div>{actions && <div className="wb-intro-actions">{actions}</div>}</header>;
}

export function SegmentedControl({ value, onChange, options, label }: {
  value: string;
  onChange: (value: string) => void;
  options: { value: string; label: string; count?: number }[];
  label: string;
}) {
  return <div className="wb-segments" role="group" aria-label={label}>
    <AnimatedBackground value={value} onValueChange={(next) => { if (next !== null) onChange(next); }} className="wb-segment-selection">
      {options.map((option) => <button key={option.value} data-id={option.value} type="button" aria-pressed={value === option.value}>
        {option.label}{option.count !== undefined && <small>{option.count}</small>}
      </button>)}
    </AnimatedBackground>
  </div>;
}

export function DetailSheet({ open, onClose, title, children }: { open: boolean; onClose: () => void; title: string; children: ReactNode }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const trigger = useRef<HTMLElement | null>(null);
  const [dialogPresented, setDialogPresented] = useState(false);
  const titleId = useId();
  const lastOpen = useRef({ title, children });
  if (open) lastOpen.current = { title, children };
  const reduced = useReducedMotion();
  const sheetDuration = reduced ? .12 : open ? .28 : .42;
  const scrimDuration = reduced ? .12 : open ? .2 : .42;
  const sheetClosed = { clipPath: reduced ? "inset(0% 0% 0% 0%)" : "inset(0% 0% 0% 100%)", opacity: 0 };
  const sheetOpen = { clipPath: "inset(0% 0% 0% 0%)", opacity: 1 };
  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    if (open && !element.open) {
      trigger.current = document.activeElement as HTMLElement;
      element.showModal();
      setDialogPresented(true);
    }
  }, [open]);
  useEffect(() => () => { dialog.current?.close(); }, []);
  return <dialog ref={dialog} className="wb-sheet-dialog" aria-labelledby={titleId} onCancel={(event) => { event.preventDefault(); onClose(); }}>
    <motion.div className="wb-sheet-scrim" aria-hidden="true" onPointerDown={onClose} initial={false} animate={{ opacity: open && dialogPresented ? 1 : 0 }} transition={{ type: "tween", duration: scrimDuration, ease: [0.23, 1, 0.32, 1] }} />
    <motion.section className="wb-sheet"
      initial={sheetClosed}
      animate={open && dialogPresented ? sheetOpen : sheetClosed}
      transition={{ type: "tween", duration: sheetDuration, ease: [0.23, 1, 0.32, 1] }}
      onAnimationComplete={() => {
        if (!open) { dialog.current?.close(); setDialogPresented(false); if (trigger.current?.isConnected) trigger.current.focus(); }
      }}>
      <header className="wb-sheet-header"><h2 id={titleId}>{open ? title : lastOpen.current.title}</h2><button type="button" className="wb-icon-button" aria-label="关闭详情" onClick={onClose} autoFocus><X size={20} /></button></header>
      <div className="wb-sheet-content">{open ? children : lastOpen.current.children}</div>
    </motion.section>
  </dialog>;
}

type MaterialMetaLike = { page?: number; meta?: { text_origin?: string; requires_original_check?: boolean; source_region?: string; sheet?: string; table_row?: number } | null };

// Provenance line for any source-text area. The OCR notice never claims the text was checked against the scan.
export function MaterialSource({ material }: { material?: MaterialMetaLike | null }) {
  if (!material) return null;
  const meta = material.meta;
  const ocr = meta?.text_origin === "ocr";
  const parts = [
    material.page ? `第 ${material.page} 页` : "",
    meta?.source_region ?? "",
    meta?.sheet ? `${meta.sheet}${meta.table_row ? ` 第 ${meta.table_row} 行` : ""}` : "",
  ].filter(Boolean);
  if (!parts.length && !ocr && !meta?.requires_original_check) return null;
  return <p className="wb-source-line">
    {parts.join(" · ")}
    {(ocr || meta?.requires_original_check) && <span className="wb-source-warn">{ocr ? "扫描识别文字，请对照原件核对" : "请对照原件核对"}</span>}
  </p>;
}

export function Notice({ tone = "info", title, children }: { tone?: "info" | "warn"; title?: string; children: ReactNode }) {
  return <div className="wb-notice" data-tone={tone} role={tone === "warn" ? "note" : undefined}>
    {title && <strong>{title}</strong>}
    <div>{children}</div>
  </div>;
}

export function EmptyState({ icon, title, description, action }: { icon?: ReactNode; title: string; description?: string; action?: ReactNode }) {
  return <div className="wb-empty">{icon && <div className="wb-empty-icon">{icon}</div>}<h2>{title}</h2>{description && <p>{description}</p>}{action && <div>{action}</div>}</div>;
}
