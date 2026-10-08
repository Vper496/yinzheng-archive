"use client";

import React, { useRef } from "react";
import {
  motion,
  useInView,
  useScroll,
  useSpring,
  useReducedMotion,
} from "framer-motion";

import { cn } from "@/lib/utils";

/**
 * TimelineAnimation — 21st.dev Advanced Stats 原件设计复刻
 * 滚动进入视口时以轻量错峰渐显；减少动态偏好下直接显示。
 *
 * 用法：<TimelineAnimation animationNum={1} timelineRef={ref}>子内容</TimelineAnimation>
 * animationNum 越大入场越晚（同一屏内错峰浮现）。
 */
interface TimelineAnimationProps {
  children: React.ReactNode;
  animationNum?: number;
  timelineRef?: React.RefObject<HTMLDivElement | null>;
  className?: string;
}

export function TimelineAnimation({
  children,
  animationNum = 1,
  timelineRef,
  className,
}: TimelineAnimationProps) {
  const localRef = useRef<HTMLDivElement>(null);
  const ref = timelineRef ?? localRef;
  const inView = useInView(ref as React.RefObject<Element>, {
    once: true,
    margin: "-80px",
  });
  const shouldReduceMotion = useReducedMotion();

  if (shouldReduceMotion) {
    return (
      <div ref={ref} className={cn("relative", className)}>
        {children}
      </div>
    );
  }

  const baseDelay = (animationNum - 1) * 0.06;

  return (
    <motion.div
      ref={ref}
      className={cn("relative", className)}
      initial={{ opacity: 0, transform: "translateY(6px)" }}
      animate={
        inView
          ? { opacity: 1, transform: "translateY(0px)" }
          : { opacity: 0, transform: "translateY(6px)" }
      }
      transition={{ duration: 0.22, ease: "easeOut", delay: baseDelay }}
    >
      {children}
    </motion.div>
  );
}

/**
 * ScrollProgress — 竖向滚动进度条（Advanced Stats 的 timeline reveal 配套）
 */
export function ScrollProgress({ className }: { className?: string }) {
  const { scrollYProgress } = useScroll();
  const scaleY = useSpring(scrollYProgress, {
    stiffness: 120,
    damping: 30,
    restDelta: 0.001,
  });

  return (
    <motion.div
      className={cn(
        "absolute left-0 top-0 bottom-0 w-[2px] origin-top bg-gradient-to-b from-primary/60 via-primary/30 to-transparent",
        className,
      )}
      style={{ scaleY }}
    />
  );
}
