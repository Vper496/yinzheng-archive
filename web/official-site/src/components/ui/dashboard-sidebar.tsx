import { useEffect, useRef, useState } from "react";
import { ArrowUpRight, FileText, FolderOpen, GitBranch, Plus, ScanLine } from "lucide-react";
import { fetchCases, workspaceKey, type CaseInfo, type CaseWorkspace, type SessionWorkspace, type WorkspaceRef } from "@/api";
import { ThemeSwitcher } from "@/components/ui/theme-switcher";
import { SideNavDock } from "@/components/ui/side-nav-dock";
import { Brand } from "@/components/ui/brand";
import { WorkbenchSelect } from "@/components/ui/workbench-select";
import { loadingNav } from "@/lib/loading";
import { CaseReview } from "@/components/workbench/CaseReview";
import { DocumentGen } from "@/components/workbench/DocumentGen";
import { EvidenceChain } from "@/components/workbench/EvidenceChain";
import { UploadCase } from "@/components/workbench/UploadCase";
import "@/components/workbench/workbench.css";

const STEPS = [
  { id: "review", title: "案件审查", icon: ScanLine },
  { id: "chain", title: "印证核验", icon: GitBranch },
  { id: "document", title: "文书初稿", icon: FileText },
] as const;
const MODULE_IDS = ["review", "chain", "timeline", "document", "upload"];
const SAVED_SESSIONS_KEY = "yinzheng:sessions:v1";
const ACTIVE_WORKSPACE_KEY = "yinzheng:active-workspace:v1";

function readSavedSessions(): SessionWorkspace[] {
  try {
    const value: unknown = JSON.parse(sessionStorage.getItem(SAVED_SESSIONS_KEY) ?? "[]");
    return Array.isArray(value) ? value.filter((item): item is SessionWorkspace => item?.kind === "session" && typeof item.id === "string" && typeof item.sessionToken === "string" && typeof item.crimeId === "string" && Array.isArray(item.materialIds)) : [];
  } catch { return []; }
}
function initialModule() {
  const id = new URLSearchParams(window.location.search).get("m") ?? "review";
  return MODULE_IDS.includes(id) ? id : "review";
}
function caseWorkspace(item?: CaseInfo, fallbackId = "A"): CaseWorkspace {
  const id = item?.case_id ?? fallbackId;
  return { kind: "case", id, label: `案例 ${id}`, crimeId: item?.crime_id };
}

export default function SidebarNavPreview() {
  const [activeId, setActiveId] = useState(initialModule);
  const [activeWorkspaceKey, setActiveWorkspaceKey] = useState(() => sessionStorage.getItem(ACTIVE_WORKSPACE_KEY) ?? "case:A");
  const [cases, setCases] = useState<CaseInfo[]>([]);
  const [sessions, setSessions] = useState<SessionWorkspace[]>(readSavedSessions);
  const [keyboard, setKeyboard] = useState(false);
  const caseRequest = useRef(0);
  const activeFlow = activeId === "timeline" ? "chain" : activeId;
  const refreshCases = () => {
    const request = ++caseRequest.current;
    fetchCases().then((items) => {
      if (request === caseRequest.current) setCases(items);
    }).catch(() => {
      if (request === caseRequest.current) setCases([]);
    });
  };
  useEffect(refreshCases, []);
  useEffect(() => {
    const onAuthUpdated = () => {
      caseRequest.current += 1;
      setCases([]);
      refreshCases();
    };
    window.addEventListener("yinzheng:api-auth-updated", onAuthUpdated);
    return () => window.removeEventListener("yinzheng:api-auth-updated", onAuthUpdated);
  }, []);
  useEffect(() => { sessionStorage.setItem(ACTIVE_WORKSPACE_KEY, activeWorkspaceKey); }, [activeWorkspaceKey]);
  useEffect(() => { sessionStorage.setItem(SAVED_SESSIONS_KEY, JSON.stringify(sessions)); }, [sessions]);
  useEffect(() => {
    const key = () => { document.documentElement.dataset.wbInput = "keyboard"; setKeyboard(true); };
    const pointer = () => { document.documentElement.dataset.wbInput = "pointer"; setKeyboard(false); };
    window.addEventListener("keydown", key);
    window.addEventListener("pointerdown", pointer);
    return () => { window.removeEventListener("keydown", key); window.removeEventListener("pointerdown", pointer); };
  }, []);

  const choices = [
    ...(cases.length ? cases : [{ case_id: "A", crime_id: "crime224" }]).map((item) => ({ value: `case:${item.case_id}`, label: `案例 ${item.case_id}` })),
    ...sessions.map((session) => ({ value: workspaceKey(session), label: `临时 · ${session.label}` })),
  ];
  const activeSession = sessions.find((item) => workspaceKey(item) === activeWorkspaceKey);
  const activeCaseId = activeWorkspaceKey.startsWith("case:") ? activeWorkspaceKey.slice(5) : "A";
  const activeWorkspace: WorkspaceRef = activeSession ?? caseWorkspace(cases.find((item) => item.case_id === activeCaseId), activeCaseId);
  const handleSelect = (id: string) => {
    setActiveId(id);
    history.replaceState(null, "", `/shell.html?m=${id}`);
  };
  const navigationItems = STEPS.map((step) => ({
    id: step.id,
    label: step.title,
    href: `/shell.html?m=${step.id}`,
    icon: <step.icon size={19} strokeWidth={1.7} />,
  }));

  return <div className="wb-app">
    <aside className="wb-sidebar">
      <Brand className="wb-brand" />
      <SideNavDock
        items={navigationItems}
        activeId={activeFlow}
        onSelect={handleSelect}
        orientation="vertical"
        labelMode="always"
        ariaLabel="办案流程"
        instant={keyboard}
        className="wb-navigation w-full max-w-none gap-[7px] border-0 bg-transparent p-0 shadow-none backdrop-blur-none"
        itemClassName="min-h-[50px] justify-start px-[15px] py-3 text-[15px]"
      />
      <div className="wb-sidebar-bottom">
        <button type="button" className="wb-nav-button" aria-current={activeId === "upload" ? "page" : undefined} onClick={() => handleSelect("upload")}><Plus size={19} strokeWidth={1.7} /><span>上传卷宗</span></button>
        <a className="wb-nav-button" href="/" onClick={(event) => { if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return; event.preventDefault(); loadingNav("/"); }}><ArrowUpRight size={18} strokeWidth={1.7} /><span>返回官网</span></a>
        <p className="wb-sidebar-note">AI 辅助 · 人工核定</p>
      </div>
    </aside>
    <main className="wb-main">
      <header className="wb-global-bar">
        <div className="wb-case-picker"><FolderOpen size={19} className="shrink-0 text-muted-foreground" /><WorkbenchSelect ariaLabel="当前卷宗" size="case" value={workspaceKey(activeWorkspace)} onValueChange={setActiveWorkspaceKey} options={choices} /></div>
        <div className="wb-global-actions"><span className="wb-global-disclosure">{activeWorkspace.kind === "case" ? "合成卷宗演示" : "匿名临时卷宗"}</span><ThemeSwitcher /><button type="button" className="wb-icon-button md:hidden" aria-label="上传卷宗" onClick={() => handleSelect("upload")}><Plus size={19} /></button></div>
      </header>
      <div className="wb-mobile-nav">
        <SideNavDock
          items={navigationItems}
          activeId={activeFlow}
          onSelect={handleSelect}
          orientation="horizontal"
          labelMode="always"
          ariaLabel="办案流程（移动端）"
          instant={keyboard}
          className="w-full max-w-none border-0 bg-transparent p-0 shadow-none backdrop-blur-none"
          itemClassName="min-w-0 flex-1 justify-center gap-1.5 px-1.5 py-2 text-sm"
        />
      </div>
      <section className="wb-module" hidden={activeId !== "review"} aria-label="案件审查"><div className="wb-module-inner"><CaseReview workspace={activeWorkspace} /></div></section>
      <section className="wb-module" hidden={activeId !== "chain" && activeId !== "timeline"} aria-label="印证核验"><div className="wb-module-inner"><EvidenceChain workspace={activeWorkspace} timelineActive={activeId === "timeline"} onTimelineChange={(value) => handleSelect(value ? "timeline" : "chain")} /></div></section>
      <section className="wb-module" hidden={activeId !== "document"} aria-label="文书初稿"><div className="wb-module-inner"><DocumentGen workspace={activeWorkspace} /></div></section>
      <section className="wb-module" hidden={activeId !== "upload"} aria-label="上传卷宗"><div className="wb-module-inner"><UploadCase cases={cases} activeWorkspace={activeWorkspace}
        onSessionCreated={(created) => setSessions((previous) => [created, ...previous.filter((item) => item.id !== created.id)])}
        onDeleted={(key) => { setSessions((previous) => previous.filter((item) => workspaceKey(item) !== key)); if (activeWorkspaceKey === key) setActiveWorkspaceKey("case:A"); }}
        onDone={(workspace) => { if (workspace.kind === "case") refreshCases(); setActiveWorkspaceKey(workspaceKey(workspace)); handleSelect("review"); }} />
      </div></section>
    </main>
  </div>;
}
