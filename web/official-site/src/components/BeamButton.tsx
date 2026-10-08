import { ArrowRight } from "lucide-react";
import { loadingNav } from "../lib/loading";

/** 主 CTA：令牌驱动（浅色=黑底白字 / 深色=金底藏青字）+ 橙紫流光描边 */
export function BeamButton({ href = "/shell.html" }: { href?: string }) {
  return (
    <a
      href={href}
      onClick={(e) => {
        if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
        e.preventDefault();
        loadingNav(href);
      }}
      className="group relative inline-flex rounded-full transition-transform duration-200 hover:-translate-y-px"
    >
      <button className="relative z-[1] inline-flex cursor-pointer items-center gap-2 rounded-full bg-primary text-primary-foreground px-[30px] py-[13px] text-[15px] font-medium transition-colors group-hover:bg-primary/90">
        进入工作台
        <ArrowRight size={15} strokeWidth={2.2} />
      </button>
      <i className="beam-ring" aria-hidden />
    </a>
  );
}
