import { GlowLayer } from "@/components/GlowLayer";
import { Aurora } from "@/components/ui/aurora";
import { Navbar } from "@/components/Navbar";
import { Hero } from "@/components/Hero";
import { Testimonials } from "@/components/Testimonials";
import { Footer } from "@/components/ui/footer-section";

export default function App() {
  return (
    <div className="min-h-svh bg-background text-foreground antialiased">
      {/* 氛围层=页面级连续光场（fixed）：鼠标泛光 + 极光，贯穿 hero 与证言区无断层 */}
      <GlowLayer />
      <Aurora className="fixed inset-0 z-0 opacity-75" amplitude={1.0} blend={0.5} speed={0.6} />
      <Navbar />
      <Hero />
      <Testimonials />
      <Footer />
    </div>
  );
}
