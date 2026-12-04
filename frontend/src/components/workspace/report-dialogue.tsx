"use client";

import { DownloadIcon } from "lucide-react";
import { toast } from "sonner";

import { downloadArtifact } from "@/core/artifacts/download";
import { artifactDownloadURL, urlOfArtifact } from "@/core/artifacts/utils";
import { useI18n } from "@/core/i18n/hooks";
import {
  dialogueOutcome,
  type ReportDialogueView,
} from "@/core/threads/report-dialogue";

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
