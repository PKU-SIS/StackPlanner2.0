"use client";

import { DownloadIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";

import { downloadArtifact } from "@/core/artifacts/download";
import { artifactDownloadURL, urlOfArtifact } from "@/core/artifacts/utils";
import { getBackendBaseURL } from "@/core/config";
import { useI18n } from "@/core/i18n/hooks";
import {
  dialogueOutcome,
  type ReportBodyDiff,
  type ReportDialogueView,
} from "@/core/threads/report-dialogue";

export function reportDiffLineClass(line: string) {
  if (line.startsWith("+") && !line.startsWith("+++"))
    return "bg-emerald-500/15 text-emerald-800 dark:text-emerald-200";
  if (line.startsWith("-") && !line.startsWith("---"))
    return "bg-red-500/15 text-red-800 dark:text-red-200";
  if (line.startsWith("@@"))
    return "bg-sky-500/10 text-sky-800 dark:text-sky-200";
  return "text-foreground";
}

export function ReportVersionDiff({
  threadId,
  versionId,
  zh,
}: {
  threadId: string;
  versionId: string;
  zh: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [diff, setDiff] = useState<ReportBodyDiff | null>(null);
  const [error, setError] = useState(false);
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    setDiff(null);
    setError(false);
    void fetch(
      `${getBackendBaseURL()}/api/threads/${encodeURIComponent(threadId)}/report-dialogue/diff?version_id=${encodeURIComponent(versionId)}`,
      {
        credentials: "include",
        signal: controller.signal,
      },
    )
      .then((response) => {
        if (!response.ok) throw new Error("Report comparison unavailable");
        return response.json() as Promise<ReportBodyDiff>;
      })
      .then((value) => {
        if (!controller.signal.aborted && value.version_id === versionId)
          setDiff(value);
      })
      .catch(() => {
        if (!controller.signal.aborted) setError(true);
      });
    return () => controller.abort();
  }, [open, threadId, versionId]);
  return (
    <>
      <button
        type="button"
        className="text-primary font-medium underline-offset-2 hover:underline"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        {open
          ? zh
            ? "收起正文改动"
            : "Hide report changes"
          : zh
            ? "查看正文改动（红删绿增）"
            : "View report changes (red removed, green added)"}
      </button>
      {open && (
        <div
          className="mt-2 flex min-w-0 flex-col gap-2"
          data-testid="report-body-diff"
        >
          {error ? (
            <p role="alert">
              {zh ? "暂时无法读取版本差异" : "Could not load version changes"}
            </p>
          ) : !diff ? (
            <p role="status">{zh ? "正在读取版本差异…" : "Loading changes…"}</p>
          ) : (
            <>
              <p className="text-muted-foreground text-xs">
                {diff.base_version_id} → {diff.version_id} ·{" "}
                <span className="text-red-700 dark:text-red-300">
                  −{diff.removed_lines}
                </span>{" "}
                /{" "}
                <span className="text-emerald-700 dark:text-emerald-300">
                  +{diff.added_lines}
                </span>{" "}
                {zh ? "行" : "lines"}
              </p>
              <p className="text-muted-foreground text-xs">
                {zh
                  ? "红色为上一版删除的正文，绿色为本版新增的正文。下载仍是未标记的正式报告。"
                  : "Red lines were removed; green lines were added. The download is the clean final report."}
              </p>
              <div
                className="bg-background max-h-[420px] min-h-0 min-w-0 overflow-y-auto rounded border"
                role="region"
                aria-label={zh ? "报告正文差异" : "Report body diff"}
              >
                {diff.lines.length === 0 ? (
                  <p className="p-3 text-sm">
                    {zh ? "正文没有变化" : "No body changes"}
                  </p>
                ) : (
                  <div className="w-full min-w-0 font-mono text-xs leading-5">
                    {diff.lines.map((line, index) => (
                      <div
                        key={index}
                        className={`px-3 [overflow-wrap:anywhere] whitespace-pre-wrap ${reportDiffLineClass(line)}`}
                      >
                        {line || " "}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </>
          )}
        </div>
      )}
    </>
  );
}

export function ReportDialogueControl({
  threadId,
  view,
  selected,
  running,
  onChange,
}: {
  threadId: string;
  view: ReportDialogueView;
  selected: boolean;
  running: boolean;
  onChange: (selected: boolean) => void;
}) {
  const { locale } = useI18n();
  const zh = locale === "zh-CN";
  if (!view.available || !view.binding) return null;
  const version =
    view.versions.findIndex(
      (item) => item.version_id === view.active_version_id,
    ) + 1;
  const finalPath = view.active_final_path;
  const finalName = finalPath?.split("/").at(-1);
  const changes = view.active_changes ?? [];
  return (
    <div
      className="bg-muted/40 mb-2 flex flex-wrap items-center gap-3 rounded-lg border px-3 py-2 text-xs"
      data-testid="report-dialogue-control"
    >
      <label className="flex items-center gap-2">
        <input
          type="checkbox"
          checked={selected}
          disabled={running}
          onChange={(event) => onChange(event.target.checked)}
        />
        {zh ? "继续修改这份报告" : "Continue this report"}
      </label>
      <span>
        {zh ? "当前版本" : "Current version"} {version || 1}
      </span>
      {finalPath && finalName && (
        <button
          type="button"
          className="text-primary inline-flex items-center gap-1 font-medium underline-offset-2 hover:underline"
          onClick={() => {
            void downloadArtifact({
              url: artifactDownloadURL(
                urlOfArtifact({
                  filepath: finalPath,
                  threadId,
                  download: true,
                }),
              ),
              filename: finalName,
            }).catch(() =>
              toast.error(zh ? "报告下载失败" : "Report download failed"),
            );
          }}
        >
          <DownloadIcon className="size-3" />
          {zh ? "下载当前报告：" : "Download current report: "}
          {finalName}
        </button>
      )}
      <span role="status" aria-live="polite">
        {dialogueOutcome(view, running, zh)}
      </span>
      {changes.length > 0 && (
        <span
          className="text-muted-foreground basis-full"
          title={changes.map((change) => change.title).join("、")}
        >
          {zh ? "本版改动章节：" : "Sections changed in this version: "}
          {changes.slice(0, 3).map((change, index) => (
            <span key={`${change.kind}:${change.title}`}>
              {index > 0 ? (zh ? "；" : "; ") : ""}
              {zh
                ? { added: "新增", changed: "修改", removed: "删除" }[
                    change.kind
                  ]
                : { added: "Added", changed: "Changed", removed: "Removed" }[
                    change.kind
                  ]}{" "}
              {change.title}
            </span>
          ))}
          {changes.length > 3 &&
            (zh
              ? ` 等 ${changes.length} 处`
              : ` and ${changes.length - 3} more`)}
        </span>
      )}
    </div>
  );
}
