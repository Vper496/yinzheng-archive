import { useEffect, useRef, useState } from "react";
import { ArrowRight, CheckCircle2, FolderCog, Trash2 } from "lucide-react";

import {
  createSession,
  deleteSession,
  fetchCrimeList,
  fetchSessionDetail,
  uploadCase,
  updateFileType,
  workspaceKey,
  type CaseInfo,
  type CrimeInfo,
  type MaterialPreview,
  type UploadFileReport,
  type SessionDetail,
  type SessionWorkspace,
  type WorkspaceRef,
} from "@/api";
import { FileUploadCard, type UploadedFile } from "@/components/ui/file-upload-card";
import { WorkbenchSelect } from "@/components/ui/workbench-select";
import { DetailSheet, PageIntro, SegmentedControl } from "./workbench-ui";

type UploadMode = "session" | "replace";

export function UploadCase({
  cases,
  activeWorkspace,
  onDone,
  onSessionCreated,
  onDeleted,
}: {
  cases: CaseInfo[];
  activeWorkspace: WorkspaceRef;
  onDone: (workspace: WorkspaceRef) => void;
  onSessionCreated: (workspace: SessionWorkspace) => void;
  onDeleted: (key: string) => void;
}) {
  const [mode, setMode] = useState<UploadMode>("session");
  const [target, setTarget] = useState("");
  const [crimeList, setCrimeList] = useState<CrimeInfo[]>([]);
  const [crimeId, setCrimeId] = useState("crime224");
  const [label, setLabel] = useState("");
  const [files, setFiles] = useState<UploadedFile[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [sessionDetail, setSessionDetail] = useState<SessionDetail | null>(null);
  const [sessionError, setSessionError] = useState("");
  const [sessionOpen, setSessionOpen] = useState(false);
  const [authVersion, setAuthVersion] = useState(0);
  const actionVersion = useRef(0);
  const [result, setResult] = useState<{
    workspace: WorkspaceRef;
    total: number;
    materials: MaterialPreview[];
    files: UploadFileReport[];
  } | null>(null);

  useEffect(() => {
    const onAuthUpdated = () => {
      actionVersion.current += 1;
      setAuthVersion((version) => version + 1);
      setBusy(false);
      setFiles((previous) => previous.map((file) => ({ ...file, status: "selected", progress: 0 })));
      setResult(null);
      setSessionDetail(null);
      setSessionError("");
      setError("");
    };
    window.addEventListener("yinzheng:api-auth-updated", onAuthUpdated);
    return () => {
      actionVersion.current += 1;
      window.removeEventListener("yinzheng:api-auth-updated", onAuthUpdated);
    };
  }, []);

  useEffect(() => {
    let active = true;
    setCrimeList([]);
    fetchCrimeList().then((items) => {
      if (!active) return;
      setCrimeList(items);
      if (items.length && !items.some((item) => item.crime_id === crimeId)) {
        setCrimeId(items[0].crime_id);
      }
    }).catch((fetchError) => {
      if (active) setError(fetchError instanceof Error ? fetchError.message : String(fetchError));
    });
    return () => { active = false; };
  }, [authVersion]);

  useEffect(() => {
    setSessionOpen(false);
    if (activeWorkspace.kind !== "session") {
      setSessionDetail(null);
      setSessionError("");
      return;
    }
    let active = true;
    setSessionDetail(null);
    setSessionError("");
    fetchSessionDetail(activeWorkspace).then((detail) => {
      if (active) {
        setSessionDetail(detail);
        setSessionError("");
      }
    }).catch((fetchError) => {
      if (active) {
        setSessionDetail(null);
        setSessionError(fetchError instanceof Error ? fetchError.message : String(fetchError));
      }
    });
    return () => { active = false; };
  }, [activeWorkspace.kind, activeWorkspace.id, authVersion]);

  const addFiles = (incoming: File[]) => {
    if (busy) return;
    const supported = /\.(docx|pdf|doc|rtf|odt|txt|xlsx|xls|png|jpg|jpeg|bmp|tif|tiff|webp)$/i;
    const documents = incoming.filter((file) => supported.test(file.name));
    const bad = incoming.filter((file) => !supported.test(file.name));
    if (bad.length) setError(`请选择 Word、PDF、扫描图片、文本或 Excel（${bad.map((file) => file.name).join("、")} 未加入）`);
    else setError("");
    if (!documents.length) return;
    setFiles((previous) => [
      ...previous,
      ...documents.map((file) => ({
        id: `${file.name}-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
        file,
        progress: 0,
        status: "selected" as const,
      })),
    ]);
  };

  const removeFile = (id: string) => {
    if (!busy) setFiles((previous) => previous.filter((file) => file.id !== id));
  };

  const submit = async () => {
    if (!files.length || busy || (mode === "replace" && !target) || (mode === "session" && !crimeId)) return;
    const requestVersion = ++actionVersion.current;
    const isCurrent = () => actionVersion.current === requestVersion;
    setBusy(true);
    setError("");
    setResult(null);
    setFiles((previous) => previous.map((file) => ({ ...file, status: "uploading", progress: 0 })));
    try {
      if (mode === "session") {
        const created = await createSession(crimeId, label.trim(), files.map((file) => file.file));
        if (!isCurrent()) return;
        onSessionCreated(created.workspace);
        setFiles((previous) => previous.map((file) => ({ ...file, progress: 100, status: "completed" })));
        setResult({ workspace: created.workspace, total: created.total, materials: created.materials, files: created.files });
      } else {
        const uploaded = await uploadCase(target, files.map((file) => file.file));
        if (!isCurrent()) return;
        const workspace: WorkspaceRef = {
          kind: "case",
          id: target,
          label: `案例 ${target}`,
          crimeId: cases.find((item) => item.case_id === target)?.crime_id,
        };
        setFiles((previous) => previous.map((file) => ({ ...file, progress: 100, status: "completed" })));
        setResult({ workspace, total: uploaded.total, materials: uploaded.materials, files: uploaded.files ?? [] });
        window.dispatchEvent(new CustomEvent("yinzheng:case-updated", { detail: { caseId: target } }));
      }
    } catch (uploadError) {
      if (!isCurrent()) return;
      setError(uploadError instanceof Error ? uploadError.message : String(uploadError));
      setFiles((previous) => previous.map((file) => ({ ...file, status: "selected", progress: 0 })));
    } finally {
      if (isCurrent()) setBusy(false);
    }
  };

  const reset = () => {
    if (busy) return;
    setFiles([]);
    setResult(null);
    setError("");
  };

  const correctType = async (filename: string, docType: string) => {
    if (!result || result.workspace.kind !== "session" || busy) return;
    setBusy(true);
    setError("");
    try {
      const report = await updateFileType(result.workspace, filename, docType);
      setResult((previous) => previous ? { ...previous,
        files: previous.files.map((file) => file.filename === filename ? report : file),
        materials: previous.materials.map((material) => material.source_file === filename ? { ...material, doc_type: docType } : material),
      } : null);
    } catch (error) {
      setError(error instanceof Error ? error.message : String(error));
    } finally { setBusy(false); }
  };

  const removeActiveSession = async () => {
    if (activeWorkspace.kind !== "session" || busy) return;
    const confirmed = window.confirm(`确定删除“${activeWorkspace.label}”吗？该临时卷宗及其案审记录将被清除。`);
    if (!confirmed) return;
    const requestVersion = ++actionVersion.current;
    const isCurrent = () => actionVersion.current === requestVersion;
    setBusy(true);
    setSessionError("");
    try {
      await deleteSession(activeWorkspace);
      if (!isCurrent()) return;
      onDeleted(workspaceKey(activeWorkspace));
      setResult((previous) => previous && workspaceKey(previous.workspace) === workspaceKey(activeWorkspace) ? null : previous);
      setSessionDetail(null);
      setSessionOpen(false);
    } catch (deleteError) {
      if (!isCurrent()) return;
      setSessionError(deleteError instanceof Error ? deleteError.message : String(deleteError));
    } finally {
      if (isCurrent()) setBusy(false);
    }
  };

  const selectedCase = cases.find((item) => item.case_id === target);
  const canSubmit = files.length > 0 && !busy && !result && (mode === "replace" ? Boolean(target) : crimeList.length > 0 && Boolean(crimeId));
  const crimeOptions = crimeList.length
    ? crimeList.map((crime) => ({ value: crime.crime_id, label: crime.crime_name }))
    : [{ value: crimeId, label: "正在读取罪名…" }];
  const targetOptions = [
    { value: "", label: "请选择案例" },
    ...cases.map((item) => ({ value: item.case_id, label: `案例 ${item.case_id} · ${crimeList.find((crime) => crime.crime_id === item.crime_id)?.crime_name ?? item.crime_id ?? "未标注罪名"}` })),
  ];

  return (
    <section className="wb-page overflow-y-auto">
      <PageIntro title="上传卷宗" description="无需固定模板或文件名。支持 Word、PDF、扫描图片、文本和 Excel，可混合上传；扫描文字会自动识别。请使用合成或已脱敏材料。" actions={activeWorkspace.kind === "session" && (
        <button type="button" className="wb-button-secondary" onClick={() => setSessionOpen(true)}><FolderCog size={17} /> 管理当前卷宗</button>
      )} />
      <div className="w-full max-w-3xl mx-auto space-y-6 pb-6">
        <SegmentedControl value={mode} onChange={(value) => { if (!busy) { setMode(value as UploadMode); setResult(null); setError(""); } }} label="上传方式"
          options={[{ value: "session", label: "新建临时卷宗" }, { value: "replace", label: "替换演示案例" }]} />

        <fieldset disabled={busy} className="wb-card space-y-6 disabled:opacity-70">
          {mode === "session" ? (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-5">
              <div className="flex flex-col gap-2 text-sm font-medium">
                <span>案件罪名</span>
                <WorkbenchSelect ariaLabel="案件罪名" value={crimeId} onValueChange={(value) => { setCrimeId(value); setResult(null); }} options={crimeOptions} />
              </div>
              <label className="flex flex-col gap-2 text-sm font-medium">
                卷宗名称
                <input value={label} onChange={(event) => { setLabel(event.target.value); setResult(null); }} maxLength={80} placeholder="可选，如：演示练习" className="h-12 rounded-xl border border-border bg-background px-3 text-sm" />
              </label>
            </div>
          ) : (
            <div className="space-y-4">
              <div className="flex flex-col gap-2 text-sm font-medium">
                <span>选择要替换的案例</span>
                <WorkbenchSelect ariaLabel="选择要替换的案例" value={target} onValueChange={(value) => { setTarget(value); setResult(null); }} options={targetOptions} />
              </div>
              <p className="text-sm leading-6 rounded-xl bg-amber-500/10 text-amber-800 dark:text-amber-200 px-4 py-3">
                {selectedCase ? `将整体覆盖案例 ${target} 的 ${selectedCase.material_count} 份材料。` : "上传后将整体覆盖所选案例的现有材料。"}
                {selectedCase?.has_mock_fixture ? "Mock 复放件保留。" : ""}
              </p>
            </div>
          )}
        </fieldset>

        <FileUploadCard disabled={busy} files={files} onFilesChange={(incoming) => { if (!busy) { setResult(null); addFiles(incoming); } }} onFileRemove={(id) => { if (!busy) { setResult(null); removeFile(id); } }}
          title="选择材料" description="" hint="Word / PDF / 图片 / TXT / Excel · 可多选 · 单文件10 MiB，合计25 MiB" browseLabel="选择文件"
          className="!rounded-[20px] !shadow-none [&_p:empty]:hidden [&_button]:!text-sm" />

        {error && <p role="alert" className="rounded-xl border border-destructive/30 bg-destructive/5 px-4 py-3 text-sm text-destructive leading-relaxed">{error}</p>}
        <div className="wb-toolbar" aria-busy={busy}>
          <div className="flex items-center gap-3">
            <button type="button" onClick={submit} disabled={!canSubmit} className="wb-button">
              {busy ? "正在解析…" : mode === "session" ? "创建卷宗" : "确认上传并替换"}
            </button>
            {(files.length > 0 || result) && <button type="button" onClick={reset} disabled={busy} className="wb-button-quiet">清空文件</button>}
          </div>
          {files.length > 0 && <span className="text-sm text-muted-foreground">已选 {files.length} 份文件</span>}
        </div>

        {result && (
          <section className="wb-card" aria-live="polite">
            <div className="flex items-center justify-between gap-5 flex-wrap">
              <div className="flex items-center gap-3">
                <CheckCircle2 size={24} className="text-emerald-600 dark:text-emerald-400 shrink-0" />
                <div><h2 className="text-lg font-semibold">卷宗解析完成</h2><p className="wb-muted mt-1">{result.workspace.label} · {result.files.length || files.length} 个文件 · {result.total} 段文字</p></div>
              </div>
              <button type="button" disabled={busy} onClick={() => onDone(result.workspace)} className="wb-button">开始审查 <ArrowRight size={17} /></button>
            </div>
            <ul className="mt-5 divide-y divide-border" aria-label="每个文件的解析结果">
              {result.files.map((file) => <li key={file.filename} className="py-3">
                <p className="text-sm font-medium break-all">{file.filename}</p>
                <p className="wb-muted mt-1">已读取 {file.material_count} 段、{file.character_count} 字{file.pages.length ? ` · ${file.pages.length} 页` : ""} · {file.doc_types.join("、")}</p>
                {!!file.regions.length && <p className="text-xs text-muted-foreground mt-1">读取位置：{file.regions.join("、")}</p>}
                {file.warnings.map((warning) => <p key={warning} className="text-sm text-amber-800 dark:text-amber-200 mt-2">{warning}</p>)}
                {result.workspace.kind === "session" && <label className="flex items-center gap-3 text-sm mt-3">
                  <span>更正文书类型</span>
                  <select disabled={busy} value={file.doc_types.length === 1 ? file.doc_types[0] : ""} onChange={(event) => { if (event.target.value) void correctType(file.filename, event.target.value); }} className="rounded-lg border border-border bg-background px-3 py-2">
                    {file.doc_types.length !== 1 && <option value="">包含多种文书，按正文分别读取</option>}
                    {["讯问笔录", "询问笔录", "司法审计报告", "合同", "发票", "银行流水", "提取笔录", "价格认定书", "其他"].map((kind) => <option key={kind} value={kind}>{kind}</option>)}
                  </select>
                </label>}
              </li>)}
            </ul>
            <details className="mt-5 border-t border-border pt-4">
              <summary className="cursor-pointer text-sm font-medium">查看解析材料</summary>
              <ul className="mt-3 divide-y divide-border">
                {result.materials.map((material) => <li key={material.material_id} className="py-4">
                  <div className="flex items-center gap-3"><span className="text-sm font-medium">{material.doc_type}</span><span className="text-xs text-muted-foreground">{material.material_id}</span></div>
                  <p className="mt-2 text-sm leading-6">{material.preview}{material.preview ? "…" : ""}</p>
                  <p className="mt-1 text-xs text-muted-foreground">{material.source_file}{material.source_region ? ` · ${material.source_region}` : ""}{material.page ? ` · 第 ${material.page} 页` : ""}{material.requires_original_check ? " · 请对照原件核对" : ""}</p>
                </li>)}
              </ul>
            </details>
          </section>
        )}
      </div>

      <DetailSheet open={sessionOpen} onClose={() => setSessionOpen(false)} title="管理临时卷宗">
        <h3 className="text-xl font-semibold mb-3">{activeWorkspace.label}</h3>
        {sessionDetail && <p className="wb-muted">{sessionDetail.material_count} 份材料 · {sessionDetail.run_ids.length} 次案审{sessionDetail.session.anonymous ? " · 匿名会话" : ""}</p>}
        {!sessionDetail && !sessionError && <p className="wb-muted">正在读取卷宗信息…</p>}
        {sessionError && <p role="alert" className="mt-4 text-sm text-destructive">{sessionError}</p>}
        <p className="wb-detail-copy mt-6">临时卷宗的访问口令仅保存在当前浏览器标签页。删除卷宗会同时清除材料与案审记录。</p>
        <button type="button" onClick={removeActiveSession} disabled={busy || activeWorkspace.kind !== "session"} className="wb-button-secondary !text-destructive mt-8">
          <Trash2 size={17} /> 删除临时卷宗
        </button>
      </DetailSheet>
    </section>
  );
}
