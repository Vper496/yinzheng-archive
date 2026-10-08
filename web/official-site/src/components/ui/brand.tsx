import { cn } from "@/lib/utils";

/** 官网与工作台共用同一个印章标识。 */
export function Brand({ className }: { className?: string }) {
  return <div className={cn("group flex items-center gap-2.5", className)}>
    <span aria-hidden="true" className="flex h-[30px] w-[30px] shrink-0 select-none items-center justify-center rounded-lg bg-brand text-[15px] font-semibold text-white shadow-[0_2px_8px_rgba(185,28,28,0.2)] transition-transform duration-150 ease-out motion-safe:group-hover:scale-[1.04]">印</span>
    <span className="text-[17px] font-semibold tracking-[0.02em]">印证</span>
  </div>;
}
