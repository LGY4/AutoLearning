import { useCallback, useEffect, useRef, useState } from "react";
import { apiGet, apiPost } from "../../api/client";
import { Spinner } from "../common/Spinner";
import { ResourceRenderer } from "./ResourceRenderer";
import type { LearningResource } from "../../types/baseline";

interface Props {
  resourceId: string;
  onClose: () => void;
  onOpenEditor: (id: string) => void;
  onNotice: (msg: string) => void;
  onError: (msg: string) => void;
}

interface SelectionResult {
  type: string;
  text: string;
  question?: { question_type: string; stem: string; options?: string[]; answer: string; explanation?: string };
  flashcard?: { front: string; back: string };
  knowledge_point?: string;
}

interface ChatTurn {
  role: "user" | "assistant";
  text: string;
}

export function ResourceReaderModal({ resourceId, onClose, onOpenEditor, onNotice, onError }: Props) {
  const [resource, setResource] = useState<LearningResource | null>(null);
  const [loading, setLoading] = useState(true);
  const [selection, setSelection] = useState("");
  const [actionLoading, setActionLoading] = useState<string | null>(null);
  const [result, setResult] = useState<SelectionResult | null>(null);
  const [chat, setChat] = useState<ChatTurn[]>([]);
  const [question, setQuestion] = useState("");
  const [asking, setAsking] = useState(false);
  const [progress, setProgress] = useState(0);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const restoredRef = useRef(false);
  const progressKey = `resource_read_progress_${resourceId}`;

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    apiGet<LearningResource>(`/resources/${resourceId}`)
      .then((d) => {
        if (cancelled) return;
        setResource(d);
        try {
          const saved = Number(localStorage.getItem(progressKey) || "0");
          if (saved > 0) setProgress(Math.min(100, saved));
        } catch { /* ignore */ }
      })
      .catch((e) => {
        if (cancelled) return;
        onError(e instanceof Error ? e.message : "加载资源失败");
        onClose();
      })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [resourceId]);

  useEffect(() => {
    if (restoredRef.current || !resource || !scrollRef.current) return;
    restoredRef.current = true;
    const el = scrollRef.current;
    try {
      const saved = Number(localStorage.getItem(progressKey) || "0");
      if (saved > 0) setTimeout(() => { el.scrollTop = ((el.scrollHeight - el.clientHeight) * saved) / 100; }, 60);
    } catch { /* ignore */ }
  }, [resource, progressKey]);

  const handleScroll = () => {
    const el = scrollRef.current;
    if (!el) return;
    const max = el.scrollHeight - el.clientHeight;
    if (max <= 0) return;
    const pct = Math.min(100, Math.max(0, Math.round((el.scrollTop / max) * 100)));
    if (Math.abs(pct - progress) >= 2) {
      setProgress(pct);
      try { localStorage.setItem(progressKey, String(pct)); } catch { /* ignore */ }
    }
  };

  const captureSelection = () => {
    const sel = (window.getSelection()?.toString() || "").trim();
    if (sel.length >= 2 && sel.length <= 400) setSelection(sel);
  };

  const runAction = async (action: string) => {
    if (!resource || actionLoading) return;
    setActionLoading(action);
    setResult(null);
    try {
      const res = await apiPost<{
        action: string; result: string; knowledge_point?: string;
        question?: SelectionResult["question"]; flashcard?: SelectionResult["flashcard"];
      }>(`/resources/${resourceId}/assistant-action`, {
        action,
        content: resource.content || "",
        selection: selection || undefined,
      });
      setResult({
        type: action,
        text: res.result,
        question: res.question,
        flashcard: res.flashcard,
        knowledge_point: res.knowledge_point || resource.knowledge_point,
      });
    } catch (e) {
      onError(e instanceof Error ? e.message : "AI 操作失败");
    } finally {
      setActionLoading(null);
    }
  };

  const saveQuestion = async () => {
    if (!result?.question) return;
    const kp = result.knowledge_point || resource?.knowledge_point || "通用";
    try {
      await apiPost("/resources/questions", {
        knowledge_point: kp,
        question_type: result.question.question_type,
        stem: result.question.stem,
        options: result.question.options || [],
        answer: result.question.answer,
        explanation: result.question.explanation || "",
        difficulty_level: "medium",
        subject: "通用",
      });
      onNotice("已加入题库");
    } catch (e) {
      onError(e instanceof Error ? e.message : "加入题库失败");
    }
  };

  const saveFlashcard = async () => {
    if (!result?.flashcard) return;
    const kp = result.knowledge_point || resource?.knowledge_point || "通用";
    try {
      await apiPost("/resources/questions", {
        knowledge_point: kp,
        question_type: "short_answer",
        stem: result.flashcard.front,
        options: [],
        answer: result.flashcard.back,
        explanation: "来自资源闪卡",
        difficulty_level: "medium",
        subject: "通用",
      });
      await apiPost("/reviews/cards", { knowledge_point: kp });
      onNotice("已保存为复习卡片，并加入复习计划");
    } catch (e) {
      onError(e instanceof Error ? e.message : "保存失败");
    }
  };

  const ask = useCallback(async () => {
    const msg = question.trim();
    if (!msg || asking || !resource) return;
    setAsking(true);
    const nextChat = [...chat, { role: "user" as const, text: msg }];
    setChat(nextChat);
    setQuestion("");
    try {
      const resp = await apiPost<{ reply: string }>("/resources/assistant", {
        message: msg,
        resource_ids: [resourceId],
        history: nextChat.slice(-6).map((c) => ({ role: c.role, content: c.text, resource_ids: [resourceId] })),
      });
      setChat((prev) => [...prev, { role: "assistant", text: resp.reply }]);
    } catch (e) {
      setChat((prev) => [...prev, { role: "assistant", text: e instanceof Error ? e.message : "回答失败，请重试" }]);
    } finally {
      setAsking(false);
    }
  }, [question, asking, resource, chat, resourceId]);

  const refTitles = (resource?.metadata?.rag_titles as string[] | undefined) || [];

  return (
    <div className="res-lib-detail-overlay" onClick={onClose} role="button" tabIndex={0} onKeyDown={(e) => e.key === "Escape" && onClose()}>
      <div className="res-lib-detail" style={{ maxWidth: 1120, width: "96vw" }} onClick={(e) => e.stopPropagation()}>
        <div className="res-lib-detail-header">
          <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap", minWidth: 0 }}>
            <strong style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{resource?.title || "沉浸阅读"}</strong>
            <span className="res-lib-card-meta">阅读进度 {progress}%</span>
          </div>
          <div style={{ display: "flex", gap: 6 }}>
            <button className="res-lib-delete" style={{ color: "#2563eb" }} onClick={() => onOpenEditor(resourceId)} type="button">编辑</button>
            <button className="res-lib-detail-close" onClick={onClose} type="button">✕</button>
          </div>
        </div>
        <div className="res-lib-detail-body">
          {loading || !resource ? (
            <div style={{ textAlign: "center", padding: 32 }}><Spinner /></div>
          ) : (
            <div style={{ display: "flex", gap: 14, alignItems: "flex-start", flexWrap: "wrap" }}>
              <div
                ref={scrollRef}
                onScroll={handleScroll}
                onMouseUp={captureSelection}
                style={{ flex: "1 1 460px", minWidth: 0, maxHeight: "68vh", overflowY: "auto", border: "1px solid var(--border-primary)", borderRadius: 8, padding: 14 }}
              >
                {refTitles.length > 0 && (
                  <div className="res-lib-card-meta" style={{ marginBottom: 8 }}>参考知识：{refTitles.join(" / ")}</div>
                )}
                <ResourceRenderer resource={resource} />
              </div>
              <div style={{ flex: "0 1 320px", minWidth: 260, display: "flex", flexDirection: "column", gap: 10, maxHeight: "68vh", overflowY: "auto" }}>
                <div style={{ border: "1px solid var(--border-primary)", borderRadius: 8, padding: 10 }}>
                  <div style={{ fontWeight: 600, fontSize: 13, marginBottom: 6 }}>✨ 选中内容操作</div>
                  {selection ? (
                    <>
                      <div className="res-lib-card-meta" style={{ marginBottom: 6, maxHeight: 60, overflow: "hidden" }}>已选：「{selection}」</div>
                      <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                        <button className="res-lib-delete" style={{ color: "#2563eb" }} onClick={() => void runAction("explain")} disabled={!!actionLoading} type="button">{actionLoading === "explain" ? "..." : "解释"}</button>
                        <button className="res-lib-delete" style={{ color: "#2563eb" }} onClick={() => void runAction("make_question")} disabled={!!actionLoading} type="button">{actionLoading === "make_question" ? "..." : "出题"}</button>
                        <button className="res-lib-delete" style={{ color: "#2563eb" }} onClick={() => void runAction("make_flashcard")} disabled={!!actionLoading} type="button">{actionLoading === "make_flashcard" ? "..." : "存为复习卡片"}</button>
                      </div>
                    </>
                  ) : (
                    <div className="res-lib-card-meta">在左侧正文中划选一段文字，可让 AI 解释、出题或生成复习卡片。</div>
                  )}
                  {result && (
                    <div style={{ marginTop: 8 }}>
                      <div className="res-lib-card-meta" style={{ whiteSpace: "pre-wrap", border: "1px solid var(--border-primary)", borderRadius: 6, padding: 8, maxHeight: 180, overflowY: "auto" }}>
                        {result.question ? (
                          <>
                            <div style={{ fontWeight: 600 }}>{result.question.stem}</div>
                            {result.question.options && result.question.options.length > 0 && <div>{result.question.options.join(" / ")}</div>}
                            <div>答案：{result.question.answer}</div>
                            {result.question.explanation && <div>解析：{result.question.explanation}</div>}
                          </>
                        ) : result.flashcard ? (
                          <>
                            <div><strong>正面：</strong>{result.flashcard.front}</div>
                            <div><strong>背面：</strong>{result.flashcard.back}</div>
                          </>
                        ) : (
                          result.text
                        )}
                      </div>
                      <div style={{ marginTop: 6, display: "flex", gap: 6, flexWrap: "wrap" }}>
                        {result.question && <button className="res-lib-delete" style={{ color: "#16a34a" }} onClick={() => void saveQuestion()} type="button">加入题库</button>}
                        {result.flashcard && <button className="res-lib-delete" style={{ color: "#16a34a" }} onClick={() => void saveFlashcard()} type="button">保存为复习卡片</button>}
                        <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => setResult(null)} type="button">忽略</button>
                      </div>
                    </div>
                  )}
                </div>

                <div style={{ border: "1px solid var(--border-primary)", borderRadius: 8, padding: 10, display: "flex", flexDirection: "column", gap: 8, flex: 1 }}>
                  <div style={{ fontWeight: 600, fontSize: 13 }}>💬 问问这篇资源</div>
                  <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                    {chat.length === 0 && <div className="res-lib-card-meta">可以问：这个知识点的重点是什么？帮我举个例子？</div>}
                    {chat.map((c, i) => (
                      <div key={i} style={{ fontSize: 13, alignSelf: c.role === "user" ? "flex-end" : "flex-start", maxWidth: "92%", padding: "6px 10px", borderRadius: 8, background: c.role === "user" ? "rgba(37,99,235,0.18)" : "rgba(255,255,255,0.05)", whiteSpace: "pre-wrap" }}>
                        {c.text}
                      </div>
                    ))}
                  </div>
                  <div style={{ display: "flex", gap: 6, marginTop: "auto" }}>
                    <input className="res-lib-search" style={{ flex: 1 }} placeholder="针对这篇资源提问..." value={question} onChange={(e) => setQuestion(e.target.value)} onKeyDown={(e) => e.key === "Enter" && void ask()} />
                    <button className="res-lib-upload-submit" type="button" onClick={() => void ask()} disabled={!question.trim() || asking}>{asking ? "..." : "发送"}</button>
                  </div>
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
