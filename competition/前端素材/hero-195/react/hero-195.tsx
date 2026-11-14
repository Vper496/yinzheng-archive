"use client";

import * as React from "react";
import {
  BarChart3,
  Download,
  History,
  Layers,
  LineChart,
  TrendingUp,
} from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { BorderBeam } from "@/components/ui/border-beam";
import { Card, CardContent } from "@/components/ui/card";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { cn } from "@/lib/utils";

/**
 * Hero 195 本体复刻 —— 21st.dev id 2197 (shadcnblockscom/hero-195)
 * 官方整合包里只附了 Card 基件，这段是按官方预览图
 * (cdn.21st.dev/shadcnblockscom/hero-195/default/preview.1747616025475.png)
 * 1:1 结构复刻的主文件：居中大标题 → 副文案 → 邮箱+下载 CTA →
 * 胶囊 Tabs 切图 → 底部出血的主视觉卡片（BorderBeam 流光描边）。
 * 图片路径换成你自己的 5 张产品截图。
 */

const TABS = [
  { value: "insights", label: "Insights", icon: TrendingUp },
  { value: "sales", label: "Sales", icon: BarChart3 },
  { value: "growth", label: "Growth", icon: LineChart },
  { value: "history", label: "History", icon: History },
  { value: "reports", label: "Reports", icon: Layers },
] as const;

const IMAGES: Record<string, string> = {
  insights: "/hero/insights.png",
  sales: "/hero/sales.png",
  growth: "/hero/growth.png",
  history: "/hero/history.png",
  reports: "/hero/reports.png",
};

export function Hero195() {
  const [active, setActive] = React.useState<string>(TABS[0].value);

  return (
    <section className="relative overflow-hidden bg-background pb-0 text-foreground">
      {/* 两侧竖细线：上下淡出，框住整屏 */}
      <div
        aria-hidden
        className="pointer-events-none absolute inset-y-0 left-4 w-px bg-gradient-to-b from-transparent via-border to-transparent md:left-10"
      />
      <div
        aria-hidden
        className="pointer-events-none absolute inset-y-0 right-4 w-px bg-gradient-to-b from-transparent via-border to-transparent md:right-10"
      />

      <div className="mx-auto flex max-w-5xl flex-col items-center px-6 pt-24 text-center md:pt-32">
        <h1 className="text-balance text-5xl font-semibold tracking-tight md:text-7xl">
          Beautiful blocks for
          <br />
          Shadcn UI.
        </h1>
        <p className="mt-5 max-w-xl text-balance text-muted-foreground md:text-lg">
          One-click copy-paste shadcn components you can use in your React
          &amp; Next.js apps.
        </p>

        <div className="mt-7 flex items-center gap-3">
          <Input
            type="email"
            placeholder="Enter your work email"
            className="h-11 w-64 rounded-full bg-muted text-left"
          />
          <Button className="h-11 rounded-full px-6">
            <Download className="mr-1.5 size-4" />
            Download
          </Button>
        </div>

        <Tabs
          value={active}
          onValueChange={setActive}
          className="mt-14 w-full"
        >
          <TabsList className="h-auto gap-1 rounded-full border bg-muted/60 p-1 backdrop-blur">
            {TABS.map((t) => (
              <TabsTrigger
                key={t.value}
                value={t.value}
                className={cn(
                  "rounded-full px-4 py-1.5 text-sm font-medium",
                  "data-[state=active]:border-border data-[state=active]:bg-background data-[state=active]:shadow-sm",
                )}
              >
                <t.icon className="mr-1.5 size-4" />
                {t.label}
              </TabsTrigger>
            ))}
          </TabsList>
        </Tabs>

        {/* 主视觉：卡片贴边出血 + 流光描边沿边巡游 */}
        <Card className="relative mt-8 w-full max-w-4xl overflow-hidden rounded-xl shadow-2xl">
          <BorderBeam size={320} duration={12} />
          <CardContent className="p-0">
            <img
              key={active}
              src={IMAGES[active]}
              alt={`${active} dashboard`}
              className="aspect-[16/10] w-full object-cover object-top"
            />
          </CardContent>
        </Card>
      </div>
    </section>
  );
}
