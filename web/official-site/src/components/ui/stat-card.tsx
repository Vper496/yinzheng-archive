// components/ui/stat-card.tsx  —— 21st.dev card-10（StatCard）原件
// 集成扩展两处：suffix（默认 "%"，计数卡传 ""）、footer（传入则替换涨跌行——案审数据无历史趋势，不造 +X% 假数据）
"use client";

import * as React from "react";
import { motion, useSpring, useTransform, animate } from "framer-motion";
import { cn } from "@/lib/utils"; // Assuming you have a `cn` utility from shadcn

// Define the props for the component
interface StatCardProps extends React.HTMLAttributes<HTMLDivElement> {
  title: string;
  value: number;
  change: number;
  changeDescription: string;
  icon: React.ReactNode;
  suffix?: string;
  footer?: React.ReactNode;
}

const StatCard = React.forwardRef<HTMLDivElement, StatCardProps>(
  ({ title, value, change, changeDescription, icon, suffix = "%", footer, className, ...props }, ref) => {

    // Determine trend for styling
    const isPositive = change >= 0;

    // Framer Motion hook for animating the number
    const motionValue = useSpring(0, {
      damping: 100,
      stiffness: 100,
    });

    // Transform the motion value to a rounded integer for display
    const displayValue = useTransform(motionValue, (latest) =>
      Math.round(latest).toLocaleString()
    );

    React.useEffect(() => {
      // Animate the value when the component mounts or the `value` prop changes
      const controls = animate(motionValue, value, {
        duration: 1.1,
        ease: "easeOut",
      });
      return controls.stop;
    }, [value, motionValue]);

    // Construct a meaningful ARIA label for accessibility
    const ariaLabel = `${title}: ${value}. Change is ${change > 0 ? '+' : ''}${change}% ${changeDescription}.`;

    // 后台标签页挂载时 rAF 冻结、计数动画不推进——跳过动画直接显示终值
    const [staticMode, setStaticMode] = React.useState(false);
    React.useEffect(() => {
      if (document.hidden) setStaticMode(true);
    }, []);

    return (
      <div
        ref={ref}
        className={cn(
          "flex flex-col gap-2 rounded-xl border border-border bg-card p-6 text-card-foreground shadow",
          className
        )}
        aria-label={ariaLabel}
        role="region"
        {...props}
      >
        {/* Main animated value */}
        <div className="flex items-baseline gap-1">
          <motion.h3 className="text-5xl font-bold tracking-tighter">
            {staticMode ? value.toLocaleString() : displayValue}
          </motion.h3>
          {suffix && (
            <span className="text-2xl font-semibold text-muted-foreground">{suffix}</span>
          )}
        </div>

        {/* Title */}
        <p className="text-base text-muted-foreground">{title}</p>

        {/* Change indicator（footer 传入时替换为如实数据行） */}
        {footer ? (
          <div className="mt-4 flex items-center gap-2">{footer}</div>
        ) : (
          <div className="mt-4 flex items-center gap-2">
            <span
              className={cn(
                "flex items-center justify-center rounded-full p-1.5",
                isPositive ? "bg-green-500/20" : "bg-red-500/20"
              )}
            >
              {icon}
            </span>
            <p className="text-sm text-muted-foreground">
              <span
                className={cn(
                  "font-semibold",
                  isPositive ? "text-green-600 dark:text-green-400" : "text-red-600 dark:text-red-400"
                )}
              >
                {isPositive ? "+" : ""}
                {change}%
              </span>
              <span> from {changeDescription}</span>
            </p>
          </div>
        )}
      </div>
    );
  }
);

StatCard.displayName = "StatCard";

export { StatCard };
