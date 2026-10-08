// Adapted from ibelick's Animated Tabs, retrieved through 21st MCP (demo 1115).
// MIT, Copyright (c) 2024 ibelick. See public/licenses/motion-primitives.txt.
// Controlled selection preserves the current workspace and backend-driven filters.
import { Children, cloneElement, useId, useState, type HTMLAttributes, type ReactElement } from "react";
import { AnimatePresence, motion, useReducedMotion, type Transition } from "framer-motion";
import { cn } from "@/lib/utils";

type ItemProps = HTMLAttributes<HTMLElement> & { "data-id": string; disabled?: boolean };
type AnimatedBackgroundProps = {
  children: ReactElement<ItemProps>[] | ReactElement<ItemProps>;
  value?: string | null;
  defaultValue?: string;
  onValueChange?: (id: string | null) => void;
  className?: string;
  transition?: Transition;
  enableHover?: boolean;
  instant?: boolean;
};

export default function AnimatedBackground({ children, value, defaultValue, onValueChange, className, transition, enableHover = false, instant = false }: AnimatedBackgroundProps) {
  const [internalValue, setInternalValue] = useState<string | null>(defaultValue ?? null);
  const activeId = value === undefined ? internalValue : value;
  const uniqueId = useId();
  const reduced = useReducedMotion();
  const keyboard = typeof document !== "undefined" && document.documentElement.dataset.wbInput === "keyboard";
  const timing: Transition = reduced || instant || keyboard ? { duration: 0 } : transition ?? { type: "spring", bounce: 0, duration: .24 };
  const select = (id: string | null) => {
    if (value === undefined) setInternalValue(id);
    onValueChange?.(id);
  };

  return Children.map(children, (child) => {
    const id = child.props["data-id"];
    const interactions: HTMLAttributes<HTMLElement> = enableHover ? {
      onMouseEnter: (event) => { child.props.onMouseEnter?.(event); if (!child.props.disabled && !event.defaultPrevented) select(id); },
      onMouseLeave: (event) => { child.props.onMouseLeave?.(event); if (!event.defaultPrevented) select(null); },
    } : {
      onClick: (event) => { child.props.onClick?.(event); if (!child.props.disabled && !event.defaultPrevented) select(id); },
    };

    return cloneElement(child, {
      ...interactions,
      className: cn("relative inline-flex", child.props.className),
    }, <>
      <AnimatePresence initial={false}>
        {activeId === id && <motion.span aria-hidden="true" layoutId={`background-${uniqueId}`}
          className={cn("pointer-events-none absolute inset-0", className)} transition={timing}
          initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} />}
      </AnimatePresence>
      <span className="relative z-10 inline-flex items-center justify-center gap-[inherit]">{child.props.children}</span>
    </>);
  });
}
