import { useState } from "react";
import { useReducedMotion } from "framer-motion";
import { TestimonialsColumn, type Testimonial } from "@/components/ui/testimonials-columns-1";

/* 首字圆标头像（内联 SVG data-URI，离线安全、合成数据不配真人照片） */
const avatar = (ch: string, bg: string) =>
  `data:image/svg+xml,${encodeURIComponent(
    `<svg xmlns='http://www.w3.org/2000/svg' width='40' height='40'><rect width='40' height='40' rx='20' fill='${bg}'/><text x='20' y='26' font-size='15' text-anchor='middle' fill='#ffffff' font-family='PingFang SC, Microsoft YaHei, sans-serif'>${ch}</text></svg>`,
  )}`;

const C1: Testimonial[] = [
  { text: "引用能逐字跳回卷宗原文，给法官讲证据链的时候心里有底。", image: avatar("林", "#1a5fb4"), name: "林律师", role: "刑事辩护律师" },
  { text: "要件覆盖红黄绿灯一目了然，缺哪块证据就补哪块。", image: avatar("蒋", "#0891b2"), name: "小蒋", role: "法学院实习律师" },
  { text: "护栏会当场拦下引用对不上的结论，这一点演示时特别有说服力。", image: avatar("齐", "#6a4c93"), name: "齐体验官", role: "产品评审" },
  { text: "时间线把散在五份笔录里的日期串成了一条线。", image: avatar("汪", "#d97706"), name: "汪助理", role: "案件辅助人员" },
];

const C2: Testimonial[] = [
  { text: "以前手工核对流水和审计报告的差额要一整天，现在勾稽冲突直接列出来。", image: avatar("郑", "#059669"), name: "郑警官", role: "经济犯罪侦查" },
  { text: "起诉意见书初稿自动生成，修改比从零写快得多。", image: avatar("何", "#1a5fb4"), name: "何书记员", role: "办案组内勤" },
  { text: "Mock 复演让每一轮演示结果完全一致，录屏一次过。", image: avatar("符", "#6a4c93"), name: "符同学", role: "演示筹备" },
  { text: "检索日志可对账，AI 说的每句话都有出处，这在司法场景是硬要求。", image: avatar("罗", "#0891b2"), name: "罗老师", role: "法学教师" },
];

const C3: Testimonial[] = [
  { text: "上传卷宗十分钟后就能看到第一批证据缺口。", image: avatar("马", "#d97706"), name: "马审核员", role: "案卷质检" },
  { text: "界面克制、信息密度高，长时间阅卷眼睛不累。", image: avatar("宋", "#059669"), name: "宋警官", role: "法制审核" },
  { text: "红黄绿灯加补证方向，跟承办人沟通省了很多来回。", image: avatar("王", "#1a5fb4"), name: "王警官", role: "办案民警" },
  { text: "结论、引用、原文三区联动，溯源只用一次点击。", image: avatar("岳", "#dc2626"), name: "岳同学", role: "产品体验" },
];

export function Testimonials() {
  const [paused, setPaused] = useState(false);
  const prefersReducedMotion = Boolean(useReducedMotion());

  return (
    <section className="relative z-[1] py-16">
      <div className="mx-auto mb-10 flex max-w-5xl flex-wrap items-center justify-center gap-4 px-6">
        <p className="text-center text-xs tracking-[0.3em] text-muted-foreground/60">
          用户反馈 · 合成演示数据
        </p>
        {!prefersReducedMotion && (
          <button
            type="button"
            aria-controls="testimonial-columns"
            aria-pressed={paused}
            onClick={() => setPaused((value) => !value)}
            className="shrink-0 rounded-full px-2 py-1 text-[11px] text-muted-foreground/70 transition-colors hover:text-foreground"
          >
            {paused ? "继续自动滚动" : "暂停自动滚动"}
          </button>
        )}
      </div>
      <div id="testimonial-columns" className="mx-auto flex h-[76svh] max-w-5xl items-start justify-center gap-6 overflow-hidden px-6 [mask-image:linear-gradient(to_bottom,transparent,#000_18%,#000_82%,transparent)]">
        <div className="hidden w-1/3 md:block">
          <TestimonialsColumn testimonials={C1} duration={26} paused={paused || prefersReducedMotion} />
        </div>
        <div className="w-full md:w-1/3">
          <TestimonialsColumn testimonials={C2} duration={34} paused={paused || prefersReducedMotion} />
        </div>
        <div className="hidden w-1/3 md:block">
          <TestimonialsColumn testimonials={C3} duration={22} paused={paused || prefersReducedMotion} />
        </div>
      </div>
    </section>
  );
}
