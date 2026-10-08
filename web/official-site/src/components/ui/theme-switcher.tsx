"use client";

import { Monitor, MoonStar, Sun } from "lucide-react";
import { motion, useReducedMotion } from "framer-motion";
import type { JSX } from "react";
import { useEffect, useState } from "react";

import { cn } from "@/lib/utils";

/* 21st theme-switcher-1 适配版：next-themes → 本地 localStorage 三态（system/light/dark）
   切换走 View Transitions 冻结交叉淡入（防全站文字低对比闪帧，见 ThemeToggle 同款修法） */

type Mode = "system" | "light" | "dark";
const KEY = "theme";

function readMode(): Mode {
  try {
    const v = localStorage.getItem(KEY);
    return v === "light" || v === "dark" ? v : "system";
  } catch {
    return "system";
  }
}

function resolveDark(mode: Mode): boolean {
  return mode === "dark" || (mode === "system" && matchMedia("(prefers-color-scheme: dark)").matches);
}

function apply(mode: Mode) {
  const isDark = resolveDark(mode);
  const root = document.documentElement;
  const flip = () => root.classList.toggle("dark", isDark);
  const rm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (rm || root.dataset.wbInput === "keyboard") { flip(); return; }
  if (!rm && typeof (document as Document & { startViewTransition?: unknown }).startViewTransition === "function") {
    (document as Document & { startViewTransition: (cb: () => void) => unknown }).startViewTransition(flip);
    return;
  }
  root.classList.add("theme-transition");
  flip();
  window.setTimeout(() => root.classList.remove("theme-transition"), 550);
}

function ThemeOption({
  icon,
  value,
  label,
  isActive,
  onClick,
}: {
  icon: JSX.Element;
  value: Mode;
  label: string;
  isActive: boolean;
  onClick: (value: Mode) => void;
}) {
  const reduced = useReducedMotion();
  return (
    <button
      className={cn(
        "relative flex size-8 cursor-pointer items-center justify-center rounded-full transition-colors [&_svg]:size-4",
        isActive ? "text-foreground" : "text-muted-foreground hover:text-foreground",
      )}
      role="radio"
      aria-checked={isActive}
      aria-label={label}
      title={label}
      onClick={() => onClick(value)}
    >
      {icon}
      {isActive && (
        <motion.div
          layoutId="theme-option"
          transition={reduced || document.documentElement.dataset.wbInput === "keyboard" ? { duration: 0 } : { type: "spring", bounce: 0, duration: 0.24 }}
          className="absolute inset-0 rounded-full border border-border bg-black/[0.05] shadow-sm dark:bg-white/10"
        />
      )}
    </button>
  );
}

const OPTIONS: { icon: JSX.Element; value: Mode; label: string }[] = [
  { icon: <Monitor />, value: "system", label: "跟随系统" },
  { icon: <Sun />, value: "light", label: "白天模式" },
  { icon: <MoonStar />, value: "dark", label: "黑夜模式" },
];

export function ThemeSwitcher({ className }: { className?: string }) {
  const [mode, setMode] = useState<Mode>(() => readMode());

  /* 跟随系统模式下，OS 明暗变化即时生效 */
  useEffect(() => {
    const mq = matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => {
      if (readMode() === "system") apply("system");
    };
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  const pick = (v: Mode) => {
    setMode(v);
    try {
      localStorage.setItem(KEY, v);
    } catch {
      /* 私密模式等存不了就仅本次生效 */
    }
    apply(v);
  };

  return (
    <motion.div
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      transition={{ duration: 0.3 }}
      className={cn(
        "inline-flex items-center gap-0.5 overflow-hidden rounded-full border border-border/60 bg-card/80 p-0.5 shadow-lg backdrop-blur-xl",
        className,
      )}
      role="radiogroup"
      aria-label="主题模式"
    >
      {OPTIONS.map((o) => (
        <ThemeOption key={o.value} icon={o.icon} value={o.value} label={o.label} isActive={mode === o.value} onClick={pick} />
      ))}
    </motion.div>
  );
}
