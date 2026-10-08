"use client";

import { useEffect, useState } from "react";
import { Moon, Sun } from "lucide-react";

import { cn } from "@/lib/utils";

/* 明暗模式切换：.dark 挂在 <html> 上，localStorage 记忆选择 */
export function ThemeToggle({ className }: { className?: string }) {
  const [dark, setDark] = useState(false);

  useEffect(() => {
    // 初始载入：直接应用，不做过渡
    const saved = localStorage.getItem("theme");
    const prefersDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
    const isDark = saved === "dark" || (!saved && prefersDark);
    setDark(isDark);
    document.documentElement.classList.toggle("dark", isDark);
  }, []);

  function toggle() {
    const next = !dark;
    setDark(next);
    localStorage.setItem("theme", next ? "dark" : "light");
    const root = document.documentElement;
    const apply = () => root.classList.toggle("dark", next);
    // 优先 View Transitions：冻结旧画面→交叉淡入，文字不经低对比中间态（不闪）
    const rm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (!rm && typeof (document as Document & { startViewTransition?: unknown }).startViewTransition === "function") {
      (document as Document & { startViewTransition: (cb: () => void) => unknown }).startViewTransition(apply);
      return;
    }
    // 兜底：不支持 VT 的浏览器用逐属性过渡（见 index.css .theme-transition）
    root.classList.add("theme-transition");
    apply();
    window.setTimeout(() => root.classList.remove("theme-transition"), 550);
  }

  return (
    <button
      onClick={toggle}
      title={dark ? "切到白天模式" : "切到黑夜模式"}
      className={cn(
        "p-2 rounded-lg text-muted-foreground hover:bg-black/5 dark:hover:bg-white/10 hover:text-foreground transition-colors cursor-pointer",
        className,
      )}
    >
      {dark ? (
        <Sun size={16} strokeWidth={1.8} />
      ) : (
        <Moon size={16} strokeWidth={1.8} />
      )}
    </button>
  );
}
