import { DotPattern } from "@/components/ui/dot-pattern";
import { BeamButton } from "@/components/BeamButton";

export function Hero() {
  return (
    <section data-home-hero className="relative flex min-h-svh flex-col overflow-hidden text-foreground">
      <DotPattern className="dot-mask" width={16} height={16} cr={1} />


      <div className="relative z-[1] mx-auto flex w-full max-w-5xl flex-1 flex-col items-center justify-center px-6 text-center">
        <h1 className="rise d1 w-full text-center text-[clamp(40px,7.5vw,72px)] font-semibold leading-[1.15] tracking-[-0.02em] text-foreground">
          <span className="relative mx-auto block w-fit whitespace-nowrap">每一个结论<span className="absolute left-full">，</span></span>
          <span className="relative mx-auto block w-fit whitespace-nowrap">都有<span className="sheen">据</span>可查<span className="absolute left-full">。</span></span>
        </h1>

        <p className="rise d2 mt-[24px] mr-[-0.18em] text-center text-[16px] leading-[1.75] tracking-[0.18em] text-muted-foreground">
          刑事证据链智能案审与文书生成平台
        </p>

        <div className="rise d3 mt-[34px] flex flex-wrap items-center justify-center">
          <BeamButton href="/shell.html" />
        </div>
      </div>

    </section>
  );
}
