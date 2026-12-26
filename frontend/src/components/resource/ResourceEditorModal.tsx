import { useCallback, useEffect, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import rehypeSanitize from "rehype-sanitize";
import { apiGet, apiPatch, apiPost } from "../../api/client";
import { Spinner } from "../common/Spinner";
import type { LearningResource } from "../../types/baseline";

interface Props {
  resourceId: string;
  onClose: () => void;
  onSaved: (id: string, title: string) => void;
  onLoadedTitle?: (id: string, title: string) => void;
  onNotice: (msg: string) => void;
  onError: (msg: string) => void;
}

function readDraft(id: string): { content: string; savedAt: string } | null {
  try {
    const raw = localStorage.getItem(`resource_draft_${id}`);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function writeDraft(id: string, content: string): string {
  const savedAt = new Date().toLocaleTimeString();
  try {
    localStorage.setItem(`resource_draft_${id}`, JSON.stringify({ content, savedAt }));
  } catch { /* ignore */ }
  return savedAt;
}

function clearDraft(id: string): void {
  try {
    localStorage.removeItem(`resource_draft_${id}`);
  } catch { /* ignore */ }
}

export function ResourceEditorModal({ resourceId, onClose, onSaved, onLoadedTitle, onNotice, onError }: Props) {
  const [loading, setLoading] = useState(true);
  const [editContent, setEditContent] = useState<{ id: string; value: string } | null>(null);
  const [editTitle, setEditTitle] = useState("");
  const [editPreview, setEditPreview] = useState(false);
  const [editServerValue, setEditServerValue] = useState("");
  const [editDraftInfo, setEditDraftInfo] = useState<string | null>(null);
  const [editExistingTags, setEditExistingTags] = useState<string[]>([]);
  const [editorAiLoading, setEditorAiLoading] = useState<string | null>(null);
  const [editorAiResult, setEditorAiResult] = useState<{
    type: string; text: string; tags?: string[];
    question?: { question_type: string; stem: string; options?: string[]; answer: string; explanation?: string };
    flashcard?: { front: string; back: string };
    knowledge_point?: string;
  } | null>(null);
  const [selectionText, setSelectionText] = useState("");
  const [resourceKp, setResourceKp] = useState("");
  const [saving, setSaving] = useState(false);

  const load = useCallback(async (id: string) => {
    setLoading(true);
    setEditorAiResult(null);
    try {
      const detail = await apiGet<LearningResource>(`/resources/${id}`);
      const serverValue = detail.content || "";
      setEditServerValue(serverValue);
      setEditTitle(detail.title || "");
      setEditPreview(false);
      setEditExistingTags(((detail.metadata as Record<string, unknown> | undefined)?.tags as string[]) || []);
      setResourceKp(detail.knowledge_point || detail.title || "");
      onLoadedTitle?.(id, detail.title);
      const draft = readDraft(id);
      if (draft && draft.content !== serverValue) {
        setEditContent({ id, value: draft.content });
        setEditDraftInfo(`已恢复本地草稿（${draft.savedAt} 自动保存）`);
      } else {
        setEditContent({ id, value: serverValue });
        setEditDraftInfo(null);
      }
    } catch (e) {
      onError(e instanceof Error ? e.message : "加载资源内容失败");
      onClose();
    } finally {
      setLoading(false);
    }
  }, [onClose, onError, onLoadedTitle]);

  useEffect(() => {
    void load(resourceId);
  }, [resourceId, load]);

  const handleEditContentChange = (value: string) => {
    if (!editContent) return;
    setEditContent({ ...editContent, value });
    const savedAt = writeDraft(editContent.id, value);
    setEditDraftInfo(`草稿已自动保存 ${savedAt}`);
  };

  const handleDiscardDraft = () => {
    if (!editContent) return;
    clearDraft(editContent.id);
    setEditContent({ id: editContent.id, value: editServerValue });
    setEditDraftInfo("已放弃本地草稿");
  };

  const handleEditorAi = async (action: string) => {
    if (!editContent || editorAiLoading) return;
    setEditorAiLoading(action);
    setEditorAiResult(null);
    try {
      const selection = (selectionText || window.getSelection()?.toString() || "").trim();
      const res = await apiPost<{
        action: string; result: string; tags?: string[]; knowledge_point?: string;
        question?: { question_type: string; stem: string; options?: string[]; answer: string; explanation?: string };
        flashcard?: { front: string; back: string };
      }>(`/resources/${editContent.id}/assistant-action`, {
        action,
        content: editContent.value,
        selection: selection || undefined,
      });
      if (action === "tags") {
        setEditorAiResult({ type: "tags", text: res.result, tags: res.tags || [] });
      } else {
        setEditorAiResult({
          type: action, text: res.result, question: res.question, flashcard: res.flashcard,
          knowledge_point: res.knowledge_point || resourceKp,
        });
      }
    } catch (e) {
      setEditorAiResult({ type: "error", text: e instanceof Error ? e.message : "AI 操作失败" });
    } finally {
      setEditorAiLoading(null);
    }
  };

  const captureTextareaSelection = (el: HTMLTextAreaElement) => {
    const sel = el.value.slice(el.selectionStart, el.selectionEnd).trim();
    setSelectionText(sel.length >= 2 && sel.length <= 400 ? sel : "");
  };

  const saveGeneratedQuestion = async () => {
    if (!editorAiResult?.question) return;
    try {
      await apiPost("/resources/questions", {
        knowledge_point: editorAiResult.knowledge_point || resourceKp || "通用",
        question_type: editorAiResult.question.question_type,
        stem: editorAiResult.question.stem,
        options: editorAiResult.question.options || [],
        answer: editorAiResult.question.answer,
        explanation: editorAiResult.question.explanation || "",
        difficulty_level: "medium",
        subject: "通用",
      });
      onNotice("已加入题库");
    } catch (e) {
      onError(e instanceof Error ? e.message : "加入题库失败");
    }
  };

  const saveGeneratedFlashcard = async () => {
    if (!editorAiResult?.flashcard) return;
    const kp = editorAiResult.knowledge_point || resourceKp || "通用";
    try {
      await apiPost("/resources/questions", {
        knowledge_point: kp,
        question_type: "short_answer",
        stem: editorAiResult.flashcard.front,
        options: [],
        answer: editorAiResult.flashcard.back,
        explanation: "来自资源闪卡",
        difficulty_level: "medium",
        subject: "通用",
      });
      await apiPost("/reviews/cards", { knowledge_point: kp });
      onNotice("已保存为复习卡片并加入复习计划");
    } catch (e) {
      onError(e instanceof Error ? e.message : "保存失败");
    }
  };

  const applyEditorAiResult = () => {
    if (!editContent || !editorAiResult) return;
    if (editorAiResult.type === "rewrite") {
      const selection = (window.getSelection()?.toString() || "").trim();
      const next = selection && editContent.value.includes(selection)
        ? editContent.value.replace(selection, editorAiResult.text)
        : editorAiResult.text;
      handleEditContentChange(next);
    } else if (editorAiResult.type === "continue") {
      handleEditContentChange(`${editContent.value.trimEnd()}\n\n${editorAiResult.text}`);
    }
    setEditorAiResult(null);
  };

  const saveEditorTags = async () => {
    if (!editContent || !editorAiResult?.tags) return;
    const merged = Array.from(new Set([...editExistingTags, ...editorAiResult.tags])).slice(0, 20);
    try {
      await apiPatch(`/resources/library/${editContent.id}`, { tags: merged });
      setEditExistingTags(merged);
      onNotice("标签已保存到资源");
    } catch (e) {
      onError(e instanceof Error ? e.message : "标签保存失败");
    }
  };

  const handleSaveContent = async () => {
    if (!editContent) return;
    const title = editTitle.trim();
    if (!title) {
      onError("标题不能为空");
      return;
    }
    setSaving(true);
    try {
      await apiPatch(`/resources/library/${editContent.id}`, { content: editContent.value, title });
      clearDraft(editContent.id);
      setEditDraftInfo(null);
      onNotice("已保存为新版本");
      onSaved(editContent.id, title);
      onClose();
    } catch (e) {
      onError(e instanceof Error ? e.message : "保存失败");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="res-lib-detail-overlay" onClick={onClose} role="button" tabIndex={0} onKeyDown={(e) => e.key === "Escape" && onClose()}>
      <div className="res-lib-detail" style={{ maxWidth: 900 }} onClick={(e) => e.stopPropagation()}>
        <div className="res-lib-detail-header">
          <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap", flex: 1 }}>
            <input
              value={editTitle}
              onChange={(e) => setEditTitle(e.target.value)}
              placeholder="资源标题"
              style={{ minWidth: 180, flex: "1 1 200px", fontWeight: 600, fontSize: 15 }}
            />
            <button className="res-lib-delete" style={{ color: editPreview ? "#9ca3af" : "#2563eb" }} onClick={() => setEditPreview(false)} type="button">编辑</button>
            <button className="res-lib-delete" style={{ color: editPreview ? "#2563eb" : "#9ca3af" }} onClick={() => setEditPreview(true)} type="button">预览</button>
          </div>
          <button className="res-lib-detail-close" onClick={onClose} type="button">✕</button>
        </div>
        <div className="res-lib-detail-body">
          {loading || !editContent ? (
            <div style={{ textAlign: "center", padding: 32 }}><Spinner /></div>
          ) : (
            <div style={{ display: "flex", gap: 12, alignItems: "flex-start", flexWrap: "wrap" }}>
              <div style={{ flex: "1 1 420px", minWidth: 0 }}>
                {editPreview ? (
                  <div style={{ border: "1px solid var(--border-primary)", borderRadius: 8, padding: 12, minHeight: 300, maxHeight: "55vh", overflow: "auto" }}>
                    <ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[rehypeSanitize]}>{editContent.value}</ReactMarkdown>
                  </div>
                ) : (
                  <>
                    <textarea
                      value={editContent.value}
                      onChange={(e) => handleEditContentChange(e.target.value)}
                      onMouseUp={(e) => captureTextareaSelection(e.currentTarget)}
                      onKeyUp={(e) => captureTextareaSelection(e.currentTarget)}
                      style={{ width: "100%", minHeight: 300, fontSize: 13, fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace" }}
                      placeholder="支持 Markdown 语法..."
                    />
                    {selectionText && (
                      <div className="res-lib-card-meta" style={{ marginTop: 6, display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
                        <span>已选：「{selectionText.length > 24 ? selectionText.slice(0, 24) + "…" : selectionText}」</span>
                        <button type="button" className="res-lib-delete" style={{ color: "#2563eb" }} onClick={() => void handleEditorAi("explain")} disabled={!!editorAiLoading}>解释</button>
                        <button type="button" className="res-lib-delete" style={{ color: "#2563eb" }} onClick={() => void handleEditorAi("make_question")} disabled={!!editorAiLoading}>出题</button>
                        <button type="button" className="res-lib-delete" style={{ color: "#2563eb" }} onClick={() => void handleEditorAi("make_flashcard")} disabled={!!editorAiLoading}>存为复习卡片</button>
                      </div>
                    )}
                  </>
                )}
                {editDraftInfo && (
                  <div className="res-lib-card-meta" style={{ marginTop: 6, display: "flex", alignItems: "center", gap: 8 }}>
                    <span>{editDraftInfo}</span>
                    <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={handleDiscardDraft} type="button">放弃草稿</button>
                  </div>
                )}
                <div style={{ marginTop: 8, display: "flex", gap: 8 }}>
                  <button className="btn-primary" onClick={() => void handleSaveContent()} disabled={saving} type="button">
                    {saving ? "保存中..." : "保存（生成新版本）"}
                  </button>
                  <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={onClose} type="button">取消</button>
                </div>
              </div>
              <div style={{ flex: "0 1 250px", minWidth: 220, border: "1px solid var(--border-primary)", borderRadius: 8, padding: 10, background: "var(--bg-card)" }}>
                <div style={{ fontWeight: 600, fontSize: 13, marginBottom: 6 }}>🤖 AI 协作</div>
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                  {[
                    { k: "summarize", l: "总结" },
                    { k: "rewrite", l: "润色" },
                    { k: "continue", l: "续写" },
                    { k: "tags", l: "提取标签" },
                  ].map((b) => (
                    <button
                      key={b.k}
                      type="button"
                      className="res-lib-delete"
                      style={{ color: "#2563eb" }}
                      onClick={() => void handleEditorAi(b.k)}
                      disabled={!!editorAiLoading}
                    >
                      {editorAiLoading === b.k ? "处理中..." : b.l}
                    </button>
                  ))}
                </div>
                <div className="res-lib-card-meta" style={{ marginTop: 6, fontSize: 11 }}>
                  选中正文后点「润色」只改写选中部分；「续写」会追加到正文末尾。
                </div>
                {editorAiResult && (
                  <div style={{ marginTop: 8 }}>
                    <div
                      className="res-lib-card-meta"
                      style={{ whiteSpace: "pre-wrap", maxHeight: 220, overflow: "auto", border: "1px solid var(--border-primary)", borderRadius: 6, padding: 8 }}
                    >
                      {editorAiResult.question ? (
                        <>
                          <div style={{ fontWeight: 600 }}>{editorAiResult.question.stem}</div>
                          {editorAiResult.question.options && editorAiResult.question.options.length > 0 && (
                            <div>{editorAiResult.question.options.join(" / ")}</div>
                          )}
                          <div>答案：{editorAiResult.question.answer}</div>
                          {editorAiResult.question.explanation && <div>解析：{editorAiResult.question.explanation}</div>}
                        </>
                      ) : editorAiResult.flashcard ? (
                        <>
                          <div><strong>正面：</strong>{editorAiResult.flashcard.front}</div>
                          <div><strong>背面：</strong>{editorAiResult.flashcard.back}</div>
                        </>
                      ) : (
                        editorAiResult.text || "（无内容）"
                      )}
                    </div>
                    <div style={{ marginTop: 6, display: "flex", gap: 6, flexWrap: "wrap" }}>
                      {(editorAiResult.type === "rewrite" || editorAiResult.type === "continue") && (
                        <button type="button" className="res-lib-delete" style={{ color: "#16a34a" }} onClick={applyEditorAiResult}>
                          {editorAiResult.type === "rewrite" ? "应用到正文" : "追加到正文"}
                        </button>
                      )}
                      {editorAiResult.type === "tags" && editorAiResult.tags && editorAiResult.tags.length > 0 && (
                        <button type="button" className="res-lib-delete" style={{ color: "#16a34a" }} onClick={() => void saveEditorTags()}>保存到资源标签</button>
                      )}
                      {editorAiResult.question && (
                        <button type="button" className="res-lib-delete" style={{ color: "#16a34a" }} onClick={() => void saveGeneratedQuestion()}>加入题库</button>
                      )}
                      {editorAiResult.flashcard && (
                        <button type="button" className="res-lib-delete" style={{ color: "#16a34a" }} onClick={() => void saveGeneratedFlashcard()}>保存为复习卡片</button>
                      )}
                      <button type="button" className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => setEditorAiResult(null)}>忽略</button>
                    </div>
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
