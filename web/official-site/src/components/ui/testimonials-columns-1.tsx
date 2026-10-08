// components/ui/testimonials-columns-1.tsx —— 21st TestimonialsColumn 原件
// 无限纵向滚动证言列（translateY -50% 循环）。适配：motion/react → framer-motion；
// 卡片样式接主题令牌（bg-card/80 + backdrop-blur 玻璃卡）；头像用内联 SVG data-URI（离线安全）。
"use client";
import React, { useEffect, useRef } from "react";
import { motion, useAnimationControls, useInView, useReducedMotion } from "framer-motion";

export interface Testimonial {
  text: string;
  image: string;
  name: string;
  role: string;
}

export const TestimonialsColumn = (props: {
  className?: string;
  testimonials: Testimonial[];
  duration?: number;
  paused?: boolean;
}) => {
  const columnRef = useRef<HTMLDivElement>(null);
  const isInView = useInView(columnRef, { amount: 0.01 });
  const controls = useAnimationControls();
  const shouldReduceMotion = useReducedMotion();
  const duration = props.duration || 10;

  useEffect(() => {
    controls.stop();
    if (shouldReduceMotion || props.paused || !isInView) return;

    controls.start({
      transform: "translateY(-50%)",
      transition: {
        duration,
        repeat: Infinity,
        ease: "linear",
        repeatType: "loop",
      },
    });

    return () => controls.stop();
  }, [controls, duration, isInView, props.paused, shouldReduceMotion]);

  return (
    <div ref={columnRef} className={props.className}>
      <motion.div
        initial={{ transform: "translateY(0)" }}
        animate={controls}
        className="flex flex-col gap-6 pb-6"
      >
        {[
          ...new Array(2).fill(0).map((_, index) => (
            <React.Fragment key={index}>
              {props.testimonials.map(({ text, image, name, role }, i) => (
                <div
                  className="max-w-xs w-full p-8 rounded-3xl border border-border bg-card/80 shadow-lg shadow-primary/10 backdrop-blur-xl"
                  key={i}
                >
                  <div className="text-sm leading-relaxed text-foreground/85">{text}</div>
                  <div className="flex items-center gap-2 mt-5">
                    <img
                      width={40}
                      height={40}
                      src={image}
                      alt={name}
                      className="h-10 w-10 rounded-full"
                    />
                    <div className="flex flex-col">
                      <div className="font-medium tracking-tight leading-5">{name}</div>
                      <div className="leading-5 opacity-60 tracking-tight">{role}</div>
                    </div>
                  </div>
                </div>
              ))}
            </React.Fragment>
          )),
        ]}
      </motion.div>
    </div>
  );
};
