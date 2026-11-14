"use client";

import * as React from "react";
import {
  FileSearch,
  FileText,
  Link2,
  Clock3,
  ArrowRight,
} from "lucide-react";

import { Button } from "@/components/ui/button";
import { BorderBeam } from "@/components/ui/border-beam";
import { Card, CardContent } from "@/components/ui/card";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { cn } from "@/lib/utils";

/**
 * Hero 195 · 印证适配版 —— 在原版骨架上换装：
 * - 深藏青底 #101826 + 金 #c9a45c 描边流光（呼应产品演示皮肤）
 * - 文案全部替换为「印证」刑事证据链智能案审平台
 * - 五个英文 Tab → 四个产品模块 Tab，配真实工作台截图
 * 色值走 arbitrary value（bg-[#101826]），不依赖主题 token，可直接丢进任何 shadcn 工程。
 */

const NAVY = "#101826";
const GOLD = "#c9a45c";
const BLUE = "#1a5fb4"; // 公检法蓝，流光渐变的另一头

const TABS = [
  { value: "review", label: "案件审查", icon: FileSearch, img: "/hero/shot-full.png" },
  { value: "chain", label: "证据链核验", icon: Link2, img: "/hero/shot-findings.png" },
  { value: "timeline", label: "时间线还原", icon: Clock3, img: "/hero/shot-events.png" },
  { value: "document", label: "文书生成", icon: FileText, img: "/hero/shot-source.png" },
] as const;

export function HeroYinzheng() {
  const [active, setActive] = React.useState<string>(TABS[0].value);
  const shot = TABS.find((t) => t.value === active) ?? TABS[0];

  return (
    <section
      className="relative overflow-hidden pb-0"
      style={{ background: NAVY, color: "#e8e6e3" }}
    >
      {/* 两侧金调竖细线：上下淡出 */}
      <div
        aria-hidden
        className="pointer-events-none absolute inset-y-0 left-4 w-px md:left-10"
        style={{
          background: `linear-gradient(to bottom, transparent, ${GOLD}33, transparent)`,
        }}
      />
      <div
        aria-hidden
        className="pointer-events-none absolute inset-y-0 right-4 w-px md:right-10"
        style={{
          background: `linear-gradient(to bottom, transparent, ${GOLD}33, transparent)`,
        }}
      />

      <div className="mx-auto flex max-w-5xl flex-col items-center px-6 pt-24 text-center md:pt-32">
        <p
          className="rounded-full border px-4 py-1 text-xs tracking-[0.2em]"
          style={{ borderColor: `${GOLD}55`, color: GOLD }}
        >
          2026 华北五省大学生计算机应用大赛 · 参赛作品
        </p>

        <h1
          className="mt-7 text-balance text-4xl font-semibold leading-tight tracking-wide md:text-6xl"
          style={{ fontFamily: '"Noto Serif SC", "Source Han Serif SC", Georgia, serif' }}
        >
          每一个结论，
          <br />
          都有<span style={{ color: GOLD }}>据</span>可查。
        </h1>

        <p className="mt-5 max-w-xl text-balance text-sm leading-relaxed md:text-base" style={{ color: "#9aa3b2" }}>
          印证 · 刑事证据链智能案审与文书生成平台
          <br />
          证据链完整性审查 · 结论全量留痕 · 文书一键初稿
        </p>

        <div className="mt-7 flex flex-col items-center gap-3 sm:flex-row">
          <Button
            className="h-11 rounded-full px-8 font-medium"
            style={{ background: GOLD, color: NAVY }}
          >
            进入工作台
            <ArrowRight className="ml-1.5 size-4" />
          </Button>
          <span className="text-xs" style={{ color: "#6f7889" }}>
            依据 414 部法规 · 双模型异构交叉审计 · 全量留痕可溯源
          </span>
        </div>

        <Tabs value={active} onValueChange={setActive} className="mt-14 w-full">
          <TabsList
            className="h-auto gap-1 rounded-full border p-1 backdrop-blur"
            style={{ background: "#ffffff0d", borderColor: "#ffffff1a" }}
          >
            {TABS.map((t) => (
              <TabsTrigger
                key={t.value}
                value={t.value}
                className={cn(
                  "rounded-full px-4 py-1.5 text-sm font-medium",
                  "text-[#9aa3b2] data-[state=active]:text-[#e8e6e3]",
                )}
                style={
                  active === t.value
                    ? { background: "#ffffff14", boxShadow: `inset 0 0 0 1px ${GOLD}44` }
                    : undefined
                }
              >
                <t.icon className="mr-1.5 size-4" />
                {t.label}
              </TabsTrigger>
            ))}
          </TabsList>
        </Tabs>

        {/* 主视觉：真实工作台截图，卡片底部出血 + 金蓝流光描边 */}
        <Card
          className="relative mt-8 w-full max-w-4xl overflow-hidden rounded-xl border shadow-2xl"
          style={{ background: "#0b1524", borderColor: "#ffffff14" }}
        >
          <BorderBeam size={320} duration={12} colorFrom={GOLD} colorTo={BLUE} />
          <CardContent className="p-0">
            <img
              key={active}
              src={shot.img}
              alt={`印证${shot.label}界面`}
              className="aspect-[16/10] w-full object-cover object-top"
            />
          </CardContent>
        </Card>
      </div>
    </section>
  );
}
