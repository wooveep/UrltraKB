import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { apiClient } from "../api/client";
import type { VlmResubmissionPreview } from "../api/types";
import { useAppStore } from "../store/useAppStore";
import { Button } from "./ui";

interface Props {
  kb: string;
  sourceId: string;
  pages: number[];
}

export function OcrRecoveryNotice({ kb, sourceId, pages }: Props) {
  const queries = useQueryClient();
  const updateDiagnostics = useAppStore((state) => state.upsertSourceDiagnostics);
  const [preview, setPreview] = useState<VlmResubmissionPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  const review = async () => {
    setBusy(true);
    setMessage("");
    try {
      const next = await apiClient.previewVlmResubmission(kb, sourceId);
      if (!next.vlm_resubmission) throw new Error("OCR 配置已变化，请刷新诊断。");
      setPreview(next);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : String(error));
    } finally {
      setBusy(false);
    }
  };

  const confirm = async () => {
    if (!preview) return;
    setBusy(true);
    setMessage("");
    try {
      await apiClient.confirmVlmResubmission(kb, preview);
      setMessage("本轮识别已结束，请查看最新诊断。");
      void queries.invalidateQueries({ queryKey: ["kb-docs", kb] });
      void queries.invalidateQueries({ queryKey: ["kb-list", kb] });
      void queries.invalidateQueries({ queryKey: ["kbs"] });
    } catch (error) {
      setMessage(error instanceof Error ? error.message : String(error));
    } finally {
      setPreview(null);
      const latest = await apiClient.getSourceDiagnostics(sourceId, kb).catch(() => null);
      if (latest) updateDiagnostics(latest);
      setBusy(false);
    }
  };

  const selection = preview?.vlm_resubmission;
  return (
    <div className="ukb-card space-y-2 p-3 text-sm">
      <p>第 {pages.join("、")} 页的云端 OCR 提交结果未知。</p>
      {selection ? (
        <div className="space-y-2">
          <p>准备重发第 {selection.pages.join("、")} 页，可能重复计费。</p>
          <p>
            本轮 OCR 次数上限 {selection.max_ocr_calls}
            {selection.max_model_calls !== null
              ? `，总模型调用上限 ${selection.max_model_calls}`
              : "，总模型调用使用任务预算"}
          </p>
          <div className="flex flex-wrap gap-2">
            <Button size="xs" loading={busy} onClick={() => void confirm()}>确认重发 OCR</Button>
            <Button size="xs" variant="subtle" disabled={busy} onClick={() => setPreview(null)}>
              取消
            </Button>
          </div>
        </div>
      ) : (
        <Button size="xs" variant="subtle" loading={busy} onClick={() => void review()}>
          查看 OCR 重发范围
        </Button>
      )}
      {message && <p role="status">{message}</p>}
    </div>
  );
}
