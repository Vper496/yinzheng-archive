// components/ui/nav-dock.tsx —— ReactBits Dock（macOS 磁性放大导航）适配版
// 追踪鼠标 X：算每个图标到鼠标的距离，越近越大（44→56px），spring 平滑回弹。
// 颜色走主题令牌（黑白双模式），图标由调用方传 lucide 节点。
"use client";

import * as React from "react";
import { motion, useMotionValue, useSpring, useTransform, type MotionValue } from "framer-motion";

import { cn } from "@/lib/utils";

export interface DockItemData {
  href: string;
  label: string;
  icon: React.ReactNode;
}

function DockItem({ href, label, icon, mouseX }: DockItemData & { mouseX: MotionValue<number> }) {
  const ref = React.useRef<HTMLAnchorElement>(null);
  const baseSize = 44;
  const magnification = 56;

  const mouseDistance = useTransform(mouseX, (val) => {
    const rect = ref.current?.getBoundingClientRect() ?? { x: 0, width: baseSize };
    return val - rect.x - rect.width / 2;
  });
  const targetSize = useTransform(mouseDistance, [-200, 0, 200], [baseSize, magnification, baseSize]);
  const size = useSpring(targetSize, { mass: 0.1, stiffness: 150, damping: 12 });

  const isActive =
    typeof window !== "undefined" &&
    window.location.pathname + window.location.search === href;

  return (
    <motion.a
      ref={ref}
      href={href}
      aria-label={label}
      className={cn(
        "flex cursor-pointer flex-col items-center justify-center gap-[2px] rounded-lg no-underline transition-colors",
        isActive ? "text-foreground" : "text-muted-foreground hover:text-foreground",
      )}
      style={{ width: size, height: size }}
    >
      <span className="flex items-center justify-center">{icon}</span>
      <span className="max-sm:hidden text-[10px] leading-none whitespace-nowrap opacity-80">{label}</span>
    </motion.a>
  );
}

export function NavDock({ items }: { items: DockItemData[] }) {
  const mouseX = useMotionValue(Infinity);
  return (
    <div
      className="flex h-full items-center gap-1"
      onMouseMove={({ pageX }) => mouseX.set(pageX)}
      onMouseLeave={() => mouseX.set(Infinity)}
    >
      {items.map((it) => (
        <DockItem key={it.href} {...it} mouseX={mouseX} />
      ))}
    </div>
  );
}
