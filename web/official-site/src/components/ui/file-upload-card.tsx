"use client";

import * as React from "react";
import { UploadCloud, X, CheckCircle2, Trash2, LoaderCircle } from "lucide-react";
import { motion, AnimatePresence, useReducedMotion } from "framer-motion";

import { cn } from "@/lib/utils";

/* 21st file-upload-card 适配版：
   ① shadcn Button/Progress 依赖 → 内置极简实现（零 radix 依赖）
   ② 文案中文化、格式提示改 .docx、扩展名徽章取自文件名（docx 的 MIME 太长）
   其余（拖拽区/逐文件进度/完成打勾/列表进出动画）保留原件行为 */

export interface UploadedFile {
  id: string;
  file: File;
  progress: number; // 0-100
  status: "selected" | "uploading" | "completed" | "error";
}

interface FileUploadCardProps {
  className?: string;
  files: UploadedFile[];
  onFilesChange: (files: File[]) => void;
  onFileRemove: (id: string) => void;
  onClose?: () => void;
  title?: string;
  description?: string;
  hint?: string;
  browseLabel?: string;
  disabled?: boolean;
}

function formatFileSize(bytes: number) {
  if (bytes === 0) return "0 KB";
  const k = 1024;
  const sizes = ["Bytes", "KB", "MB", "GB", "TB"];
  const i = Math.floor(Math.log(bytes) / Math.log(k));
  return parseFloat((bytes / Math.pow(k, i)).toFixed(2)) + " " + sizes[i];
}

export const FileUploadCard = React.forwardRef<HTMLDivElement, FileUploadCardProps>(
  (
    {
      className,
      files = [],
      onFilesChange,
      onFileRemove,
      onClose,
      title = "上传卷宗文件",
      description = "选择并上传卷宗 DOCX 或 PDF 文档",
      hint = "支持 DOCX 和 PDF，可多选（讯问笔录、银行流水、审计报告等各一份）",
      browseLabel = "浏览文件",
      disabled = false,
    },
    ref,
  ) => {
    const [isDragging, setIsDragging] = React.useState(false);
    const fileInputRef = React.useRef<HTMLInputElement>(null);
    const reduced = useReducedMotion();

    const handleDragEnter = (e: React.DragEvent<HTMLDivElement>) => {
      e.preventDefault();
      e.stopPropagation();
      setIsDragging(true);
    };
    const handleDragLeave = (e: React.DragEvent<HTMLDivElement>) => {
      e.preventDefault();
      e.stopPropagation();
      setIsDragging(false);
    };
    const handleDragOver = (e: React.DragEvent<HTMLDivElement>) => {
      e.preventDefault();
      e.stopPropagation();
    };
    const handleDrop = (e: React.DragEvent<HTMLDivElement>) => {
      e.preventDefault();
      e.stopPropagation();
      setIsDragging(false);
      const dropped = Array.from(e.dataTransfer.files);
      if (!disabled && dropped.length > 0) onFilesChange(dropped);
    };
    const handleFileSelect = (e: React.ChangeEvent<HTMLInputElement>) => {
      const selected = Array.from(e.target.files || []);
      if (selected.length > 0) onFilesChange(selected);
      e.target.value = "";
    };

    const cardVariants = {
      hidden: { opacity: 0, transform: reduced ? "translateY(0px)" : "translateY(8px)" },
      visible: { opacity: 1, transform: "translateY(0px)" },
    };
    const fileItemVariants = {
      hidden: { opacity: 0, transform: reduced ? "translateX(0px)" : "translateX(-8px)" },
      visible: { opacity: 1, transform: "translateX(0px)" },
    };

    return (
      <motion.div
        ref={ref}
        variants={cardVariants}
        initial="hidden"
        animate="visible"
        transition={{ duration: 0.22, ease: "easeOut" }}
        className={cn("w-full bg-background rounded-xl border border-border shadow-sm", className)}
      >
        <div className="p-6">
          <div className="flex items-start justify-between">
            <div className="flex items-center gap-4">
              <div>
                <h3 className="text-lg font-semibold text-foreground">{title}</h3>
                {description && <p className="text-sm text-muted-foreground mt-1">{description}</p>}
              </div>
            </div>
            {onClose && (
              <button
                onClick={onClose}
                className="inline-flex items-center justify-center w-8 h-8 rounded-full text-muted-foreground hover:bg-black/5 dark:hover:bg-white/10 hover:text-foreground transition-colors cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            )}
          </div>

          <div
            onDragEnter={handleDragEnter}
            onDragLeave={handleDragLeave}
            onDragOver={handleDragOver}
            onDrop={handleDrop}
            onClick={() => { if (!disabled) fileInputRef.current?.click(); }}
            aria-disabled={disabled}
            className={cn(
              "mt-6 border-2 border-dashed rounded-lg p-8 flex flex-col items-center justify-center text-center transition-colors duration-200 cursor-pointer",
              isDragging ? "border-primary bg-primary/10" : "border-muted-foreground/30 hover:border-primary/50",
            )}
          >
            <input ref={fileInputRef} type="file" multiple accept=".docx,.pdf,.doc,.rtf,.odt,.txt,.xlsx,.xls,.png,.jpg,.jpeg,.bmp,.tif,.tiff,.webp" className="hidden" disabled={disabled} onChange={handleFileSelect} />
            <UploadCloud className="w-8 h-8 text-muted-foreground mb-4" />
            <p className="font-semibold text-foreground">选择文件或拖拽到此处</p>
            <p className="text-sm text-muted-foreground mt-2">{hint}</p>
            <button
              type="button"
              disabled={disabled}
              onClick={(event) => { event.stopPropagation(); fileInputRef.current?.click(); }}
              className="mt-4 h-10 px-4 rounded-lg border border-border bg-background text-sm font-medium text-foreground transition-colors hover:bg-black/5 dark:hover:bg-white/10 cursor-pointer"
            >
              {browseLabel}
            </button>
          </div>
        </div>

        {files.length > 0 && (
          <div className="p-6 border-t border-border">
            <ul className="space-y-4">
              <AnimatePresence>
                {files.map((file) => (
                  <motion.li
                    key={file.id}
                    variants={fileItemVariants}
                    initial="hidden"
                    animate="visible"
                    exit="hidden"
                    layout={!reduced}
                    className="flex items-center justify-between"
                  >
                    <div className="flex items-center gap-3 min-w-0">
                      <div className="w-10 h-10 shrink-0 flex items-center justify-center rounded-md bg-muted text-xs font-bold text-muted-foreground">
                        {(file.file.name.split(".").pop() ?? "FILE").toUpperCase().slice(0, 4)}
                      </div>
                      <div className="flex-1 min-w-0">
                        <p className="text-sm font-medium text-foreground truncate max-w-[150px] sm:max-w-xs">{file.file.name}</p>
                        <div className="text-xs text-muted-foreground">
                          <span>{formatFileSize(file.file.size)}</span>
                          <span className="mx-1">•</span>
                          <span
                            className={cn(
                              file.status === "uploading" && "text-primary",
                              file.status === "completed" && "text-green-500",
                              file.status === "error" && "text-destructive",
                            )}
                          >
                            {file.status === "uploading"
                              ? "正在解析…"
                              : file.status === "error"
                                ? "失败"
                                : file.status === "completed"
                                  ? "已就绪"
                                  : "待上传"}
                          </span>
                        </div>
                      </div>
                    </div>

                    <div className="flex items-center gap-2 shrink-0">
                      {file.status === "uploading" && <LoaderCircle aria-label="正在解析" size={18} className="animate-spin text-muted-foreground" />}
                      {file.status === "completed" && <CheckCircle2 className="w-5 h-5 text-green-500" />}
                      <button
                        type="button"
                        disabled={disabled}
                        onClick={() => onFileRemove(file.id)}
                        className="inline-flex items-center justify-center w-8 h-8 rounded-full text-muted-foreground hover:bg-black/5 dark:hover:bg-white/10 hover:text-foreground transition-colors cursor-pointer"
                        title="移除"
                      >
                        {file.status === "completed" ? <Trash2 className="w-4 h-4" /> : <X className="w-4 h-4" />}
                      </button>
                    </div>
                  </motion.li>
                ))}
              </AnimatePresence>
            </ul>
          </div>
        )}
      </motion.div>
    );
  },
);
FileUploadCard.displayName = "FileUploadCard";
