// 21st BottomNavBar 适配：保留胶囊与按压反馈，扩展为可控的横向 / 竖向工作台导航。
"use client";

import * as React from "react";
import { motion, useReducedMotion } from "framer-motion";

import { cn } from "@/lib/utils";

const LABEL_WIDTH = 72;

export interface SideNavItem {
  id?: string;
  label: string;
  href: string;
  icon: React.ReactNode;
}

export interface SideNavDockProps {
  items: SideNavItem[];
  logo?: React.ReactNode;
  footer?: React.ReactNode;
  className?: string;
  itemClassName?: string;
  orientation?: "vertical" | "horizontal";
  labelMode?: "hover" | "always";
  activeId?: string | null;
  activeHref?: string | null;
  onSelect?: (id: string, item: SideNavItem) => void;
  ariaLabel?: string;
  instant?: boolean;
}

function DockLink({
  item,
  active,
  labelMode,
  instant,
  layoutId,
  className,
  onSelect,
}: {
  item: SideNavItem;
  active: boolean;
  labelMode: "hover" | "always";
  instant: boolean;
  layoutId: string;
  className?: string;
  onSelect?: SideNavDockProps["onSelect"];
}) {
  const [hovered, setHovered] = React.useState(false);
  const [focused, setFocused] = React.useState(false);
  const [pressed, setPressed] = React.useState(false);
  const showLabel = hovered || focused;
  const itemId = item.id ?? item.href;
  const content = <>
    {active && <motion.span
      aria-hidden="true"
      layoutId={layoutId}
      className="pointer-events-none absolute inset-0 rounded-full bg-card shadow-[0_2px_9px_#00000007] ring-1 ring-border/80"
      transition={instant ? { duration: 0 } : { type: "spring", bounce: 0, duration: .26 }}
    />}
    <span data-dock-icon className={cn("relative z-10 flex shrink-0 items-center justify-center", active && "text-primary [color:var(--wb-accent,var(--color-primary))]")}>{item.icon}</span>
    {labelMode === "always" ? (
      <span className="relative z-10 whitespace-nowrap">{item.label}</span>
    ) : (
      <motion.span
        aria-hidden="true"
        initial={false}
        animate={{ width: showLabel ? LABEL_WIDTH : 0, opacity: showLabel ? 1 : 0, marginLeft: showLabel ? 8 : 0 }}
        transition={instant ? { duration: 0 } : { width: { type: "spring", stiffness: 350, damping: 32 }, opacity: { duration: .16 }, marginLeft: { duration: .16 } }}
        className="relative z-10 flex max-w-[72px] items-center overflow-hidden"
      >
        <span className="select-none whitespace-nowrap text-xs font-medium">{item.label}</span>
      </motion.span>
    )}
  </>;
  const props = {
    "aria-label": item.label,
    "aria-current": active ? "page" as const : undefined,
    "data-dock-item": itemId,
    initial: false as const,
    animate: { scale: pressed && !instant ? .97 : 1 },
    transition: instant ? { duration: 0 } : { type: "spring" as const, stiffness: 500, damping: 35 },
    onPointerEnter: (event: React.PointerEvent<HTMLElement>) => { if (event.pointerType !== "touch") setHovered(true); },
    onPointerLeave: () => { setHovered(false); setPressed(false); },
    onPointerDown: (event: React.PointerEvent<HTMLElement>) => { if (event.button === 0) setPressed(true); },
    onPointerUp: () => setPressed(false),
    onPointerCancel: () => setPressed(false),
    onFocus: () => setFocused(true),
    onBlur: () => { setFocused(false); setPressed(false); },
    className: cn(
      "relative isolate flex min-h-9 min-w-9 items-center rounded-full border-0 bg-transparent px-2.5 py-2 text-left",
      "text-muted-foreground",
      "hover:bg-muted/70 hover:text-foreground",
      labelMode === "always" && "min-h-11 gap-3 text-sm font-medium",
      active && "font-semibold text-foreground hover:bg-transparent",
      className,
    ),
  };

  // 受控工作台使用按钮切模块；旧官网调用继续使用原有链接。
  return onSelect
    ? <motion.button {...props} type="button" onClick={() => onSelect(itemId, item)}>{content}</motion.button>
    : <motion.a {...props} href={item.href}>{content}</motion.a>;
}

export function SideNavDock({
  items,
  logo,
  footer,
  className,
  itemClassName,
  orientation = "horizontal",
  labelMode = "hover",
  activeId,
  activeHref,
  onSelect,
  ariaLabel = "顶部导航",
  instant = false,
}: SideNavDockProps) {
  const id = React.useId();
  const nav = React.useRef<HTMLElement>(null);
  const [keyboard, setKeyboard] = React.useState(false);
  const reduced = useReducedMotion();
  const staticMotion = Boolean(instant || keyboard || reduced);
  const vertical = orientation === "vertical";

  function onKeyDown(event: React.KeyboardEvent<HTMLElement>) {
    setKeyboard(true);
    const previousKey = vertical ? "ArrowUp" : "ArrowLeft";
    const nextKey = vertical ? "ArrowDown" : "ArrowRight";
    if (![previousKey, nextKey, "Home", "End"].includes(event.key)) return;
    const links = Array.from(nav.current?.querySelectorAll<HTMLElement>("[data-dock-item]") ?? []);
    const current = links.indexOf(document.activeElement as HTMLElement);
    if (current < 0 || !links.length) return;
    event.preventDefault();
    const next = event.key === "Home" ? 0 : event.key === "End" ? links.length - 1
      : (current + (event.key === nextKey ? 1 : -1) + links.length) % links.length;
    links[next].focus();
  }

  return <nav
    ref={nav}
    aria-label={ariaLabel}
    onKeyDownCapture={onKeyDown}
    onPointerDownCapture={() => setKeyboard(false)}
    className={cn(
      "flex max-w-[95vw] gap-0.5 rounded-full border border-border bg-card/80 p-1 shadow-lg backdrop-blur-xl",
      vertical ? "flex-col items-stretch rounded-[26px]" : "items-center",
      className,
    )}
  >
    {logo}
    {items.map((item) => <DockLink
      key={item.id ?? item.href}
      item={item}
      active={activeId !== undefined ? activeId === (item.id ?? item.href) : activeHref !== undefined && activeHref === item.href}
      labelMode={labelMode}
      instant={staticMotion}
      layoutId={`side-nav-dock-${id}`}
      className={itemClassName}
      onSelect={onSelect}
    />)}
    {footer && <><span className={vertical ? "mx-2 my-0.5 h-px shrink-0 bg-border" : "mx-0.5 h-5 w-px shrink-0 bg-border"} aria-hidden="true" />{footer}</>}
  </nav>;
}
