import { useCallback, useEffect, useState } from "react";
import { apiPost } from "../../api/client";
import { Spinner } from "../common/Spinner";

interface AssistantResource {
  resource_id: string;
  title: string;
  knowledge_point: string;
  resource_type: string;
  status: string;
  source_type: string;
  quality_score: number;
  tags: string[];
}

interface AssistantProposal {
  action: string;
  resource_ids: string[];
  tag?: string | null;
  description: string;
  label?: string;
}

interface AssistantResponse {
  action: string;
  reply: string;
  results?: AssistantResource[];
  suggestions?: Array<{ resource_id: string; title: string; tags: string[] }>;
  suggested_tags?: string[];
  proposal?: AssistantProposal;
}

interface HistoryEntry {
  role: "user" | "assistant";
  text: string;
  data?: AssistantResponse;
  proposalDone?: string;
}

interface Props {
  selectedIds: string[];
  onOpenResource: (id: string) => void;
  onApplied?: () => void;
}

const QUICK_QUESTIONS = [
  { label: "概览我的资源", msg: "概览我的资源" },
  { label: "检查重复/低质量资源", msg: "检查重复和低质量资源" },
  { label: "总结选中资源", msg: "总结选中的资源" },
  { label: "为选中资源推荐标签", msg: "为选中的资源推荐标签" },
  { label: "归档草稿", msg: "帮我归档草稿" },
];

const STATUS_LABELS: Record<string, string> = {
  draft: "草稿", generated: "已生成", reviewing: "审核中", published: "已发布", archived: "已归档", failed: "失败", deleted: "已删除",
};

const HISTORY_KEY = "res_assistant_history_v1";

function loadStoredHistory(): HistoryEntry[] {
  try {
    const raw = localStorage.getItem(HISTORY_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.slice(-20) : [];
  } catch {
    return [];
  }
}

export function LibraryAssistantPanel({ selectedIds, onOpenResource, onApplied }: Props) {
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [history, setHistory] = useState<HistoryEntry[]>(() => loadStoredHistory());

  useEffect(() => {
    try {
      localStorage.setItem(HISTORY_KEY, JSON.stringify(history.slice(-20)));
    } catch { /* ignore */ }
  }, [history]);

  const ask = useCallback(async (messageOverride?: string) => {
    const msg = (messageOverride ?? input).trim();
    if (!msg && selectedIds.length === 0) {
      setError("请输入问题，或先勾选资源");
      return;
    }
    setLoading(true);
    setError(null);
    const apiHistory = history.slice(-6).map((h) => ({
      role: h.role,
      content: h.text,
      resource_ids: h.data?.results?.map((r) => r.resource_id).slice(0, 10)
        ?? h.data?.proposal?.resource_ids?.slice(0, 10)
        ?? [],
    }));
    setHistory((prev) => [...prev, { role: "user", text: msg || "（基于选中的资源）" }]);
    try {
      const resp = await apiPost<AssistantResponse>("/resources/assistant", {
        message: msg,
        resource_ids: selectedIds,
        history: apiHistory,
      });
      setHistory((prev) => [...prev, { role: "assistant", text: resp.reply, data: resp }]);
      if (messageOverride === undefined) setInput("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "助手请求失败");
      setHistory((prev) => [...prev, { role: "assistant", text: "助手请求失败，请稍后重试。" }]);
    } finally {
      setLoading(false);
    }
  }, [input, selectedIds, history]);

  const confirmProposal = useCallback(async (entryIdx: number, proposal: AssistantProposal) => {
    setConfirming(true);
    setError(null);
    try {
      const res = await apiPost<{ affected: number; requested: number }>("/resources/assistant/confirm", {
        action: proposal.action,
        resource_ids: proposal.resource_ids,
        tag: proposal.tag ?? null,
      });
      const summary = `已执行：${proposal.description}（影响 ${res.affected}/${res.requested} 项）`;
      setHistory((prev) => prev.map((h, i) => (i === entryIdx ? { ...h, proposalDone: summary } : h)));
      onApplied?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : "执行失败");
    } finally {
      setConfirming(false);
    }
  }, [onApplied]);

  const applyTag = useCallback(async (tag: string, ids: string[]) => {
    if (!tag || ids.length === 0) return;
    setError(null);
    try {
      const res = await apiPost<{ affected: number; requested: number }>("/resources/library/batch", {
        resource_ids: ids,
        action: "add_tag",
        tag,
      });
      setHistory((prev) => [...prev, { role: "assistant", text: `已为 ${res.affected}/${res.requested} 个资源添加标签「${tag}」。` }]);
      onApplied?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : "添加标签失败");
    }
  }, [onApplied]);

  return (
    <div className="res-lib-card" style={{ marginBottom: 12 }}>
      <div className="res-lib-card-top">
        <span className="res-lib-type" style={{ background: "#eef2ff", color: "#2563eb" }}>🤖 资源助手</span>
        <span className="res-lib-kp">
          搜索资源 · 资源概览 · 总结内容 · 推荐标签 · 批量操作建议{selectedIds.length > 0 ? `（已选 ${selectedIds.length} 项）` : ""}
        </span>
        {history.length > 0 && (
          <button
            type="button"
            className="res-lib-delete"
            style={{ marginLeft: "auto", color: "#9ca3af", fontSize: 12 }}
            onClick={() => { setHistory([]); setError(null); }}
          >
            清空对话
          </button>
        )}
      </div>
      <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 8 }}>
        {QUICK_QUESTIONS.map((q) => (
          <button
            key={q.msg}
            type="button"
            className="res-lib-delete"
            style={{ color: "#2563eb" }}
            onClick={() => void ask(q.msg)}
            disabled={loading}
          >
            {q.label}
          </button>
        ))}
      </div>
      <div style={{ display: "flex", gap: 8, marginTop: 8 }}>
        <input
          className="res-lib-search"
          style={{ flex: 1 }}
          placeholder="问我：找一下关于排序的资源 / 总结第一个 / 为这些资源推荐标签"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter") void ask(); }}
        />
        <button
          className="res-lib-upload-submit"
          type="button"
          onClick={() => void ask()}
          disabled={loading || (!input.trim() && selectedIds.length === 0)}
        >
          {loading ? "思考中..." : "问助手"}
        </button>
      </div>
      {error && <div className="res-lib-error" style={{ marginTop: 6 }}>{error}</div>}
      {loading && <div style={{ marginTop: 6 }}><Spinner /></div>}
      {history.length > 0 && (
        <div style={{ marginTop: 10, display: "flex", flexDirection: "column", gap: 8 }}>
          {history.map((entry, idx) => (
            <div key={idx} style={{ borderLeft: entry.role === "user" ? "3px solid #cbd5e1" : "3px solid #2563eb", paddingLeft: 8 }}>
              <div className="res-lib-card-meta" style={{ fontWeight: 600, marginBottom: 2 }}>
                {entry.role === "user" ? "我" : "🤖 资源助手"}
              </div>
              <div className="res-lib-card-meta" style={{ whiteSpace: "pre-wrap", lineHeight: 1.6 }}>{entry.text}</div>
              {entry.data?.results && entry.data.results.length > 0 && (
                <div style={{ display: "flex", flexDirection: "column", gap: 4, marginTop: 6, alignItems: "flex-start" }}>
                  {entry.data.results.slice(0, 8).map((r) => (
                    <button
                      key={r.resource_id}
                      type="button"
                      className="res-lib-delete"
                      style={{ textAlign: "left", color: "var(--text-secondary)" }}
                      onClick={() => onOpenResource(r.resource_id)}
                    >
                      《{r.title}》 · {r.knowledge_point} · {STATUS_LABELS[r.status] || r.status}
                    </button>
                  ))}
                </div>
              )}
              {entry.data?.suggestions && entry.data.suggestions.map((s) => s.tags.length > 0 && (
                <div key={s.resource_id} style={{ marginTop: 6, display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                  <span className="res-lib-card-meta">《{s.title}》建议：</span>
                  {s.tags.map((t) => (
                    <button
                      key={t}
                      type="button"
                      className="res-lib-delete"
                      style={{ color: "#2563eb" }}
                      onClick={() => void applyTag(t, [s.resource_id])}
                    >
                      + {t}
                    </button>
                  ))}
                </div>
              ))}
              {entry.data?.proposal && (
                <div style={{ marginTop: 6 }}>
                  {entry.proposalDone ? (
                    <div className="res-lib-card-meta" style={{ color: "#16a34a" }}>{entry.proposalDone}</div>
                  ) : (
                    <button
                      type="button"
                      className="res-lib-upload-submit"
                      onClick={() => void confirmProposal(idx, entry.data!.proposal!)}
                      disabled={confirming}
                    >
                      {confirming ? "执行中..." : (entry.data.proposal.label || "确认执行")}
                    </button>
                  )}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
