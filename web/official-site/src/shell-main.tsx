import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { MotionConfig } from "framer-motion";
import "./index.css";
import SidebarNavPreview from "@/components/ui/dashboard-sidebar";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <MotionConfig reducedMotion="user">
      <SidebarNavPreview />
    </MotionConfig>
  </StrictMode>,
);
