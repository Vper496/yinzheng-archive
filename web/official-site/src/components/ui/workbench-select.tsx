import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { Check, ChevronDown } from "lucide-react";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";

export interface WorkbenchSelectOption {
  value: string;
  label: string;
}

export function WorkbenchSelect({
  options,
  value,
  onValueChange,
  ariaLabel,
  size = "field",
  className = "",
  disabled = false,
}: {
  options: WorkbenchSelectOption[];
  value: string;
  onValueChange: (value: string) => void;
  ariaLabel: string;
  size?: "case" | "field" | "compact";
  className?: string;
  disabled?: boolean;
}) {
  const id = useId();
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const optionRefs = useRef<Array<HTMLDivElement | null>>([]);
  const search = useRef("");
  const searchTimer = useRef<number | null>(null);
  const reduced = useReducedMotion();
  const selectedIndex = options.findIndex((option) => option.value === value);
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(Math.max(0, selectedIndex));

  useEffect(() => {
    if (!open) return;
    const handleOutsidePointer = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", handleOutsidePointer);
    return () => document.removeEventListener("pointerdown", handleOutsidePointer);
  }, [open]);

  useEffect(() => {
    if (!open) setActiveIndex(Math.max(0, selectedIndex));
    else optionRefs.current[activeIndex]?.scrollIntoView({ block: "nearest" });
  }, [activeIndex, open, selectedIndex]);

  useEffect(() => () => {
    if (searchTimer.current !== null) window.clearTimeout(searchTimer.current);
  }, []);

  const choose = (index: number) => {
    const option = options[index];
    if (!option) return;
    onValueChange(option.value);
    setOpen(false);
    trigger.current?.focus();
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLButtonElement>) => {
    if (disabled || !options.length) return;
    switch (event.key) {
      case "ArrowDown":
        event.preventDefault();
        if (open) setActiveIndex((current) => Math.min(options.length - 1, current + 1));
        else { setActiveIndex(Math.max(0, selectedIndex)); setOpen(true); }
        return;
      case "ArrowUp":
        event.preventDefault();
        if (open) setActiveIndex((current) => Math.max(0, current - 1));
        else { setActiveIndex(Math.max(0, selectedIndex - 1)); setOpen(true); }
        return;
      case "Home":
        event.preventDefault();
        setActiveIndex(0);
        setOpen(true);
        return;
      case "End":
        event.preventDefault();
        setActiveIndex(options.length - 1);
        setOpen(true);
        return;
      case "Enter":
      case " ":
        event.preventDefault();
        if (open) choose(activeIndex);
        else { setActiveIndex(Math.max(0, selectedIndex)); setOpen(true); }
        return;
      case "Escape":
        if (open) { event.preventDefault(); setOpen(false); }
        return;
      case "Tab":
        setOpen(false);
        return;
      default: {
        if (event.key.length !== 1 || event.altKey || event.ctrlKey || event.metaKey) return;
        event.preventDefault();
        const character = event.key.toLocaleLowerCase();
        const nextSearch = `${search.current}${character}`;
        search.current = [...nextSearch].every((item) => item === nextSearch[0]) ? character : nextSearch;
        if (searchTimer.current !== null) window.clearTimeout(searchTimer.current);
        searchTimer.current = window.setTimeout(() => { search.current = ""; }, 700);
        const start = (open ? activeIndex : selectedIndex) + 1;
        const match = Array.from({ length: options.length }, (_, offset) => (start + offset + options.length) % options.length)
          .find((index) => options[index].label.toLocaleLowerCase().startsWith(search.current));
        if (match !== undefined) { setActiveIndex(match); setOpen(true); }
      }
    }
  };

  const selected = selectedIndex >= 0 ? options[selectedIndex] : undefined;
  const active = options[activeIndex];

  return <div ref={root} className={`wb-select ${className}`} data-size={size} data-open={open || undefined}>
    <button
      ref={trigger}
      id={`${id}-trigger`}
      type="button"
      className="wb-select-trigger"
      role="combobox"
      aria-label={ariaLabel}
      aria-haspopup="listbox"
      aria-expanded={open}
      aria-controls={open ? `${id}-listbox` : undefined}
      aria-activedescendant={open && active ? `${id}-option-${activeIndex}` : undefined}
      disabled={disabled || !options.length}
      onClick={() => {
        if (open) setOpen(false);
        else { setActiveIndex(Math.max(0, selectedIndex)); setOpen(true); }
      }}
      onKeyDown={handleKeyDown}
    >
      <span className="wb-select-value">{selected?.label ?? "请选择"}</span>
      <ChevronDown size={16} aria-hidden="true" className="wb-select-chevron" />
    </button>
    <AnimatePresence initial={false}>
      {open && <motion.div
        id={`${id}-listbox`}
        className="wb-select-menu"
        role="listbox"
        aria-label={ariaLabel}
        initial={{ opacity: 0, transform: reduced ? "translateY(0)" : "translateY(-5px) scale(.98)" }}
        animate={{ opacity: 1, transform: "translateY(0) scale(1)" }}
        exit={{ opacity: 0, transform: reduced ? "translateY(0)" : "translateY(-4px) scale(.98)", pointerEvents: "none" }}
        transition={{ duration: reduced ? .12 : .18, ease: [0.23, 1, 0.32, 1] }}
      >
        {options.map((option, index) => <div
          key={option.value}
          ref={(element) => { optionRefs.current[index] = element; }}
          id={`${id}-option-${index}`}
          role="option"
          aria-selected={value === option.value}
          data-highlighted={activeIndex === index || undefined}
          className="wb-select-option"
          onMouseEnter={() => setActiveIndex(index)}
          onClick={() => choose(index)}
        >
          <span className="wb-select-option-label">{option.label}</span>
          {value === option.value && <Check size={16} aria-hidden="true" className="wb-select-check" />}
        </div>)}
      </motion.div>}
    </AnimatePresence>
  </div>;
}
