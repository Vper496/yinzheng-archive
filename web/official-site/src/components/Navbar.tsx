import { ThemeSwitcher } from "@/components/ui/theme-switcher";
import { Brand } from "@/components/ui/brand";

/** 悬浮顶栏：左 logo + 右三态主题切换（跟随系统/亮/暗，弹簧滑块） */
export function Navbar() {
  return (
    <header className="rise fixed inset-x-0 top-0 z-20">
      <div className="relative mx-auto flex h-16 w-full max-w-5xl items-center justify-between px-6">
        <Brand />

        <ThemeSwitcher />
      </div>
    </header>
  );
}
