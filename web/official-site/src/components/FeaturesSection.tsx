import { useState } from "react";

import { cn } from "@/lib/utils";
import { loadingNav } from "@/lib/loading";

/**
 * 产品展示区 —— 结构取自 21st.dev Hero 195 原始组件
 * （shadcnblockscom/hero-195：胶囊 Tab 切图 + 截图卡 + BorderBeam 流光描边），
 * 动画内核换成已验证的旋转圆盘方案（原版 @property 方案有竞态）。
 */

const TABS = [
  { label: "案件审查", img: "/shot-full.png", alt: "印证案件审查工作台" },
  { label: "证据链核验", img: "/shot-findings.png", alt: "证据链核验与结论列表" },
  { label: "时间线还原", img: "/shot-events.png", alt: "流水线事件流与时间线" },
  { label: "文书生成", img: "/shot-source.png", alt: "材料原文溯源面板" },
] as const;

export function FeaturesSection() {
  const [active, setActive] = useState(0);
  const tab = TABS[active];

  return (
    <section className="relative bg-white py-24 md:py-28">
      <div className="mx-auto flex w-full max-w-5xl flex-col items-center px-6">
        <h2 className="text-3xl font-semibold tracking-tight text-neutral-900 md:text-4xl">
          四步走完一次案审
        </h2>
        <p className="mt-3 text-sm text-neutral-500">
          流水线全程留痕 · 每条结论可回溯到卷宗原文
        </p>

        {/* 胶囊 Tab（Hero 195 原版样式：灰底容器 + 白色活动页签） */}
        <div
          className="mt-10 inline-flex flex-wrap justify-center gap-1 rounded-full bg-neutral-100 p-1.5"
          role="tablist"
          aria-label="产品模块"
        >
          {TABS.map((t, i) => (
            <button
              key={t.label}
              role="tab"
              aria-selected={i === active}
              onClick={() => setActive(i)}
              className={cn(
                "cursor-pointer rounded-full px-5 py-2 text-sm font-medium transition-[background-color,color,box-shadow]",
                i === active
                  ? "bg-white text-neutral-900 shadow-sm ring-1 ring-neutral-200"
                  : "text-neutral-500 hover:text-neutral-900",
              )}
            >
              {t.label}
            </button>
          ))}
        </div>

        {/* 截图卡 + 流光描边 */}
        <figure className="relative mt-8 w-full">
          <img
            key={tab.label}
            src={tab.img}
            alt={tab.alt}
            className="block w-full rounded-[11px] border border-neutral-200 shadow-[0_24px_60px_rgba(0,0,0,0.10)]"
            draggable={false}
          />
          <i className="beam-frame" aria-hidden />
        </figure>

        <p className="mt-8 text-center text-xs tracking-[0.04em] text-neutral-400">
          以上为工作台真实界面 ·{" "}
          <a
            href="/shell.html"
            onClick={(e) => {
              if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
              e.preventDefault();
              loadingNav("/shell.html");
            }}
            className="underline decoration-neutral-300 underline-offset-4 transition-colors hover:text-neutral-600"
          >
            立即体验
          </a>
        </p>
      </div>
    </section>
  );
}
