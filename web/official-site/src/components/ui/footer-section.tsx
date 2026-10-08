'use client';

import React from 'react';
import type { ComponentProps, ReactNode } from 'react';
import { motion, useReducedMotion } from 'framer-motion';

import { loadingNav } from '@/lib/loading';

/* 21st footer-section 适配版：motion/react→framer-motion；示例链接→印证真实可达链接
   （四模块深链走幕布转场）；社交栏→演示说明（纯文本，不做死链） */

interface FooterLink {
  title: string;
  href?: string; /* 无 href = 纯文本说明项（不可点） */
}

interface FooterSectionData {
  label: string;
  links: FooterLink[];
}

const footerLinks: FooterSectionData[] = [
  {
    label: '产品',
    links: [
      { title: '案件审查', href: '/shell.html?m=review' },
      { title: '证据链核验', href: '/shell.html?m=chain' },
      { title: '时间线还原', href: '/shell.html?m=timeline' },
      { title: '文书生成', href: '/shell.html?m=document' },
    ],
  },
  {
    label: '平台',
    links: [
      { title: '进入工作台', href: '/shell.html' },
      { title: '返回顶部', href: '#' },
      { title: '刷新页面', href: '/' },
    ],
  },
  {
    label: '演示说明',
    links: [
      { title: '案例卷宗为合成演示数据' },
      { title: '真实模式接入多模型交叉复核' },
      { title: '结论溯源与拦截全程留痕' },
    ],
  },
];

export function Footer() {
  return (
    <footer className="relative mx-auto flex w-full max-w-5xl flex-col items-center justify-center rounded-t-4xl border-t border-border/60 bg-[radial-gradient(35%_128px_at_50%_0%,rgba(255,255,255,0.06),transparent)] px-6 py-12 md:rounded-t-[2.5rem] lg:py-16">
      {/* 顶缘发光线 */}
      <div className="absolute top-0 right-1/2 left-1/2 h-px w-1/3 -translate-x-1/2 -translate-y-1/2 rounded-full bg-foreground/20 blur" />

      <div className="grid w-full gap-8 xl:grid-cols-3 xl:gap-8">
        <AnimatedContainer className="space-y-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-[30px] w-[30px] select-none items-center justify-center rounded-lg bg-[#b91c1c] text-[15px] font-semibold text-white shadow-[0_2px_8px_rgba(185,28,28,0.25)]">
              印
            </div>
            <span className="text-[17px] font-semibold tracking-[0.02em]">印证</span>
          </div>
          <p className="text-sm leading-relaxed text-muted-foreground">
            刑事证据链智能案审与文书生成平台
          </p>
          <p className="text-sm text-muted-foreground">
            © {new Date().getFullYear()} 印证 · 华北计算机大赛参赛作品
          </p>
        </AnimatedContainer>

        <div className="mt-10 grid grid-cols-2 gap-8 md:grid-cols-3 xl:col-span-2 xl:mt-0">
          {footerLinks.map((section, index) => (
            <AnimatedContainer key={section.label} delay={0.1 + index * 0.1}>
              <div className="mb-10 md:mb-0">
                <h3 className="text-xs font-semibold tracking-[0.2em] text-muted-foreground/70">{section.label}</h3>
                <ul className="mt-4 space-y-2 text-sm text-muted-foreground">
                  {section.links.map((link) => (
                    <li key={link.title}>
                      {link.href ? (
                        <a
                          href={link.href}
                          onClick={(e) => {
                            /* 跨页跳转走幕布转场；锚点/本页刷新走默认行为 */
                            if (!link.href || link.href === '#') return;
                            if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
                            if (!link.href.startsWith('/shell')) return;
                            e.preventDefault();
                            loadingNav(link.href);
                          }}
                          className="inline-flex items-center transition-colors duration-200 hover:text-foreground"
                        >
                          {link.title}
                        </a>
                      ) : (
                        <span>{link.title}</span>
                      )}
                    </li>
                  ))}
                </ul>
              </div>
            </AnimatedContainer>
          ))}
        </div>
      </div>
    </footer>
  );
}

type ViewAnimationProps = {
  delay?: number;
  className?: ComponentProps<typeof motion.div>['className'];
  children: ReactNode;
};

function AnimatedContainer({ className, delay = 0.1, children }: ViewAnimationProps) {
  const shouldReduceMotion = useReducedMotion();

  if (shouldReduceMotion) {
    return <div className={className}>{children}</div>;
  }

  return (
    <motion.div
      initial={{ transform: 'translateY(4px)', opacity: 0 }}
      whileInView={{ transform: 'translateY(0px)', opacity: 1 }}
      viewport={{ once: true }}
      transition={{ delay, duration: 0.28, ease: 'easeOut' }}
      className={className}
    >
      {children}
    </motion.div>
  );
}
