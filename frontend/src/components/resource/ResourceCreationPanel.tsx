import { useState } from "react";
import { apiDelete, apiGet, apiPost, apiPostForm } from "../../api/client";
import { useTaskPolling } from "../../hooks/useTaskPolling";

type CreateTab = "upload" | "ai" | "ppt" | "template" | "quick";

interface UploadPreview {
  filename: string;
  size: number;
  parse_status: string;
  parse_error: string | null;
  char_count: number;
  content_preview: string;
}

interface ResourceTemplate {
  id: string;
  name: string;
  description: string;
  resource_type: string;
  content: string;
  builtin?: boolean;
}

interface Props {
  userId?: string;
  filterFolder: string;
  workspace?: string;
  createTab: CreateTab;
  onChangeTab: (tab: CreateTab) => void;
  onCreated: () => void;
  onError: (msg: string) => void;
  onNotice: (msg: string) => void;
  onOpenEditor: (id: string, title: string) => void;
}

const TYPE_LABELS: Record<string, string> = {
  document: "文档", quiz: "题目", mindmap: "思维导图", video: "视频",
  animation: "动画", code_case: "代码", reading: "阅读", flowchart: "流程图", ppt: "PPT",
};

const ACCEPT = ".md,.markdown,.txt,.json,.py,.js,.ts,.java,.c,.cpp,.html,.htm,.css,.csv,.pdf,.docx,.pptx,.xlsx,.png,.jpg,.jpeg";

export function ResourceCreationPanel({ userId, filterFolder, workspace, createTab, onChangeTab, onCreated, onError, onNotice, onOpenEditor }: Props) {
  // Upload
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploadTitle, setUploadTitle] = useState("");
  const [uploading, setUploading] = useState(false);
  const [uploadPreview, setUploadPreview] = useState<UploadPreview | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [batchImporting, setBatchImporting] = useState(false);
  const [importResults, setImportResults] = useState<Array<{ file: File; title: string; ok: boolean; error?: string }>>([]);

  // AI generate
  const [genKp, setGenKp] = useState("");
  const [genSubject, setGenSubject] = useState("数据结构");
  const [genType, setGenType] = useState("document");
  const [genLoading, setGenLoading] = useState(false);

  // PPT
  const [pptKp, setPptKp] = useState("");
  const [pptSubject, setPptSubject] = useState("数据结构");
  const [pptLoading, setPptLoading] = useState(false);

  // Templates
  const [templates, setTemplates] = useState<ResourceTemplate[]>([]);
  const [templateModalOpen, setTemplateModalOpen] = useState(false);
  const [templateNew, setTemplateNew] = useState<{ templateId: string; type: string; title: string; content: string; folder: string } | null>(null);
  const [templateSaving, setTemplateSaving] = useState(false);
  const [skillForm, setSkillForm] = useState<{ name: string; description: string; content: string } | null>(null);
  const [skillSaving, setSkillSaving] = useState(false);

  // Quick capture
  const [quickCapture, setQuickCapture] = useState("");
  const [quickCapturing, setQuickCapturing] = useState(false);

  // Celery task polling for quick AI generation
  const { startPolling: startGeneratePolling } = useTaskPolling({
    endpoint: "/resources/tasks",
    intervalMs: 2000,
    maxAttempts: 90,
    onDone: () => {
      setGenLoading(false);
      setGenKp("");
      onCreated();
    },
    onError: (msg) => {
      setGenLoading(false);
      onError(msg === "任务超时" ? "生成超时，请稍后在资源库查看" : (msg || "生成资源失败"));
    },
  });

  // ── Upload ──
  const handlePreviewUpload = async () => {
    if (!uploadFile) return;
    setPreviewLoading(true);
    setUploadPreview(null);
    try {
      const formData = new FormData();
      formData.append("file", uploadFile);
      const preview = await apiPostForm<UploadPreview>("/resources/upload/preview", formData);
      setUploadPreview(preview);
    } catch (e) {
      onError(e instanceof Error ? e.message : "解析预览失败");
    } finally {
      setPreviewLoading(false);
    }
  };

  const handleUpload = async () => {
    if (!uploadFile || !uploadTitle.trim() || !userId) return;
    setUploading(true);
    try {
      const formData = new FormData();
      formData.append("user_id", userId);
      formData.append("title", uploadTitle.trim());
      formData.append("resource_type", "document");
      formData.append("workspace", (workspace || "").trim());
      formData.append("file", uploadFile);
      await apiPostForm("/resources/upload", formData);
      setUploadFile(null);
      setUploadTitle("");
      setUploadPreview(null);
      onCreated();
    } catch (e) {
      onError(e instanceof Error ? e.message : "上传失败");
    } finally {
      setUploading(false);
    }
  };

  const uploadSingleFile = async (file: File, title: string) => {
    const formData = new FormData();
    formData.append("title", title);
    formData.append("resource_type", "document");
    formData.append("workspace", (workspace || "").trim());
    formData.append("file", file);
    await apiPostForm("/resources/upload", formData);
  };

  const handleBatchImport = async (fileList: FileList | null) => {
    const files = Array.from(fileList || []);
    if (files.length === 0) return;
    setBatchImporting(true);
    setImportResults([]);
    const results: Array<{ file: File; title: string; ok: boolean; error?: string }> = [];
    for (const f of files) {
      const title = f.name.replace(/\.[^.]+$/, "").slice(0, 80) || "未命名";
      try {
        await uploadSingleFile(f, title);
        results.push({ file: f, title, ok: true });
      } catch (e) {
        results.push({ file: f, title, ok: false, error: e instanceof Error ? e.message : "上传失败" });
      }
      setImportResults([...results]);
    }
    setBatchImporting(false);
    onCreated();
  };

  const retryImportItem = async (idx: number) => {
    const item = importResults[idx];
    if (!item) return;
    try {
      await uploadSingleFile(item.file, item.title);
      setImportResults((prev) => prev.map((r, i) => (i === idx ? { ...r, ok: true, error: undefined } : r)));
      onCreated();
    } catch (e) {
      setImportResults((prev) => prev.map((r, i) => (i === idx ? { ...r, ok: false, error: e instanceof Error ? e.message : "上传失败" } : r)));
    }
  };

  // ── AI generate ──
  const handleQuickGenerate = async () => {
    if (!genKp.trim() || !userId) return;
    setGenLoading(true);
    try {
      const resp = await apiPost<{ celery_task_id: string }>("/resources/generate-async", {
        user_id: userId,
        subject: genSubject.trim() || "通用",
        knowledge_point: genKp.trim(),
        resource_types: [genType],
        difficulty: "medium",
      });
      const taskId = resp?.celery_task_id;
      if (taskId) {
        startGeneratePolling(taskId);
      } else {
        setGenLoading(false);
        setGenKp("");
        onCreated();
      }
    } catch (e) {
      setGenLoading(false);
      onError(e instanceof Error ? e.message : "生成资源失败");
    }
  };

  // ── PPT ──
  const handleGeneratePPT = async () => {
    if (!pptKp.trim()) return;
    setPptLoading(true);
    try {
      const res = await fetch("/api/v1/resources/generate-ppt", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${localStorage.getItem("autolearning_access_token") || ""}`,
        },
        body: JSON.stringify({ knowledge_point: pptKp.trim(), subject: pptSubject.trim() || "通用", difficulty: "medium" }),
      });
      if (!res.ok) {
        const t = await res.text();
        throw new Error(t.slice(0, 140));
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${pptKp.trim()}.pptx`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (e) {
      onError(e instanceof Error ? e.message : "PPT 生成失败");
    } finally {
      setPptLoading(false);
    }
  };

  // ── Templates ──
  const openTemplates = async () => {
    try {
      const data = await apiGet<ResourceTemplate[]>("/resources/skills");
      setTemplates(data || []);
      setTemplateModalOpen(true);
    } catch (e) {
      onError(e instanceof Error ? e.message : "加载技能模板失败");
    }
  };

  const refreshSkills = async () => {
    try {
      const data = await apiGet<ResourceTemplate[]>("/resources/skills");
      setTemplates(data || []);
    } catch { /* ignore */ }
  };

  const deleteSkill = async (id: string) => {
    try {
      await apiDelete(`/resources/skills/${encodeURIComponent(id)}`);
      onNotice("自定义技能已删除");
      await refreshSkills();
    } catch (e) {
      onError(e instanceof Error ? e.message : "删除失败");
    }
  };

  const createSkill = async () => {
    if (!skillForm || !skillForm.name.trim()) return;
    setSkillSaving(true);
    try {
      await apiPost("/resources/skills", {
        name: skillForm.name.trim(),
        description: skillForm.description.trim(),
        content: skillForm.content,
        resource_type: "document",
      });
      setSkillForm(null);
      onNotice("自定义技能已保存");
      await refreshSkills();
    } catch (e) {
      onError(e instanceof Error ? e.message : "保存技能失败");
    } finally {
      setSkillSaving(false);
    }
  };

  const handleUseTemplate = (t: ResourceTemplate) => {
    setTemplateModalOpen(false);
    setTemplateNew({
      templateId: t.id,
      type: t.resource_type,
      title: "",
      content: t.content,
      folder: filterFolder && filterFolder !== "__none__" ? filterFolder : "",
    });
  };

  const handleSaveTemplateResource = async () => {
    if (!templateNew || !templateNew.title.trim()) {
      onError("请输入标题");
      return;
    }
    setTemplateSaving(true);
    try {
      const created = await apiPost<{ resource_id: string; title: string }>("/resources/manual", {
        title: templateNew.title.trim(),
        content: templateNew.content,
        resource_type: templateNew.type,
        folder: templateNew.folder.trim(),
        workspace: (workspace || "").trim(),
      });
      setTemplateNew(null);
      onNotice("已从模板创建资源，可直接开始编写");
      onCreated();
      onOpenEditor(created.resource_id, created.title);
    } catch (e) {
      onError(e instanceof Error ? e.message : "创建失败");
    } finally {
      setTemplateSaving(false);
    }
  };

  // ── Quick capture ──
  const handleQuickCapture = async () => {
    const text = quickCapture.trim();
    if (!text) return;
    setQuickCapturing(true);
    try {
      const firstLine = text.split("\n")[0].slice(0, 40);
      const title = firstLine || `随手记录 ${new Date().toLocaleString()}`;
      const created = await apiPost<{ resource_id: string; title: string }>("/resources/manual", {
        title,
        content: text,
        resource_type: "document",
        folder: filterFolder && filterFolder !== "__none__" ? filterFolder : "",
        workspace: (workspace || "").trim(),
      });
      setQuickCapture("");
      onNotice("已创建草稿并打开编辑器，可继续编写");
      onCreated();
      onOpenEditor(created.resource_id, created.title);
    } catch (e) {
      onError(e instanceof Error ? e.message : "快速记录失败");
    } finally {
      setQuickCapturing(false);
    }
  };

  return (
    <>
      <div className="res-lib-card" style={{ marginBottom: 12 }}>
        <div className="res-lib-tabs" style={{ marginBottom: 10 }}>
          {([
            { key: "upload", label: "上传导入" },
            { key: "ai", label: "AI 生成" },
            { key: "ppt", label: "PPT" },
            { key: "template", label: "模板新建" },
            { key: "quick", label: "快速记录" },
          ] as const).map((t) => (
            <button
              key={t.key}
              type="button"
              className={`res-lib-tab ${createTab === t.key ? "active" : ""}`}
              onClick={() => onChangeTab(t.key)}
            >
              {t.label}
            </button>
          ))}
        </div>

        {createTab === "upload" && (
          <>
            <div className="res-lib-upload">
              <input
                className="res-lib-upload-title"
                placeholder="资源标题"
                value={uploadTitle}
                onChange={(e) => setUploadTitle(e.target.value)}
              />
              <label className="res-lib-upload-btn">
                {uploadFile ? uploadFile.name : "选择文件"}
                <input
                  type="file"
                  accept={ACCEPT}
                  onChange={(e) => { setUploadFile(e.target.files?.[0] ?? null); setUploadPreview(null); }}
                  hidden
                />
              </label>
              <button
                className="res-lib-upload-submit"
                onClick={handlePreviewUpload}
                disabled={!uploadFile || previewLoading}
                type="button"
                style={{ background: "var(--bg-card)", color: "var(--text-secondary)" }}
              >
                {previewLoading ? "解析中..." : "解析预览"}
              </button>
              <button
                className="res-lib-upload-submit"
                onClick={handleUpload}
                disabled={!uploadFile || !uploadTitle.trim() || uploading}
                type="button"
              >
                {uploading ? "上传中..." : "确认入库"}
              </button>
              <label className="res-lib-upload-btn" style={{ background: "var(--bg-card)", color: "var(--text-secondary)" }}>
                {batchImporting ? "批量导入中..." : "批量导入"}
                <input
                  type="file"
                  multiple
                  accept={ACCEPT}
                  onChange={(e) => { void handleBatchImport(e.target.files); e.target.value = ""; }}
                  disabled={batchImporting}
                  hidden
                />
              </label>
            </div>
            {uploadPreview && (
              <div className="res-lib-card" style={{ marginTop: 10 }}>
                <div className="res-lib-card-top">
                  <span className={`res-lib-type ${uploadPreview.parse_status === "ok" ? "res-lib-correct" : "res-lib-wrong"}`}>
                    {uploadPreview.parse_status === "ok" ? "解析成功" : "解析失败"}
                  </span>
                  <span className="res-lib-kp">{uploadPreview.filename}</span>
                  <span style={{ marginLeft: "auto", fontSize: 12, color: "#9ca3af" }}>
                    {Math.round(uploadPreview.size / 1024)} KB · 可提取 {uploadPreview.char_count} 字
                  </span>
                </div>
                {uploadPreview.parse_status === "ok" ? (
                  <div className="res-lib-card-meta" style={{ whiteSpace: "pre-wrap", marginTop: 6 }}>
                    {uploadPreview.content_preview}{uploadPreview.char_count > uploadPreview.content_preview.length ? "…" : ""}
                  </div>
                ) : (
                  <div className="res-lib-error" style={{ marginTop: 6 }}>{uploadPreview.parse_error || "无法提取文本内容"}</div>
                )}
              </div>
            )}
            {importResults.length > 0 && (
              <div className="res-lib-card" style={{ marginTop: 10 }}>
                <div className="res-lib-card-top">
                  <span className="res-lib-type">导入队列</span>
                  <span className="res-lib-kp">
                    成功 {importResults.filter((r) => r.ok).length} / 失败 {importResults.filter((r) => !r.ok).length}
                  </span>
                </div>
                {importResults.map((r, idx) => (
                  <div key={idx} className="res-lib-card-meta" style={{ marginTop: 4, display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                    <span style={{ color: r.ok ? "#16a34a" : "#ef4444" }}>{r.ok ? "✓" : "✗"}</span>
                    <span>{r.file.name}</span>
                    {!r.ok && (
                      <>
                        <span className="res-lib-error" style={{ display: "inline" }}>{r.error}</span>
                        <button className="res-lib-delete" style={{ color: "#2563eb" }} onClick={() => void retryImportItem(idx)} type="button">重试</button>
                      </>
                    )}
                  </div>
                ))}
              </div>
            )}
          </>
        )}

        {createTab === "ai" && (
          <div className="res-lib-upload">
            <input
              className="res-lib-upload-title"
              placeholder="知识点（如：快速排序）"
              value={genKp}
              onChange={(e) => setGenKp(e.target.value)}
            />
            <input
              className="res-lib-upload-title"
              style={{ maxWidth: 120 }}
              placeholder="学科"
              value={genSubject}
              onChange={(e) => setGenSubject(e.target.value)}
            />
            <select className="res-lib-select" value={genType} onChange={(e) => setGenType(e.target.value)}>
              {Object.entries(TYPE_LABELS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
            <button
              className="res-lib-upload-submit"
              onClick={() => void handleQuickGenerate()}
              disabled={!genKp.trim() || genLoading}
              type="button"
            >
              {genLoading ? "生成中..." : "生成资源"}
            </button>
          </div>
        )}

        {createTab === "ppt" && (
          <div className="res-lib-upload">
            <input
              className="res-lib-upload-title"
              placeholder="PPT 知识点（如：快速排序）"
              value={pptKp}
              onChange={(e) => setPptKp(e.target.value)}
            />
            <input
              className="res-lib-upload-title"
              style={{ maxWidth: 140 }}
              placeholder="学科"
              value={pptSubject}
              onChange={(e) => setPptSubject(e.target.value)}
            />
            <button
              className="res-lib-upload-submit"
              onClick={handleGeneratePPT}
              disabled={!pptKp.trim() || pptLoading}
              type="button"
            >
              {pptLoading ? "生成中..." : "生成PPT"}
            </button>
          </div>
        )}

        {createTab === "template" && (
          <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
            <button type="button" className="res-lib-upload-submit" onClick={() => void openTemplates()}>
              浏览模板
            </button>
            <span className="res-lib-card-meta">学习笔记 · 错题复盘 · 阅读笔记 · 项目记录</span>
          </div>
        )}

        {createTab === "quick" && (
          <div style={{ display: "flex", gap: 8 }}>
            <input
              className="res-lib-search"
              style={{ flex: 1 }}
              placeholder="写一句话创建笔记并进入编辑器..."
              value={quickCapture}
              onChange={(e) => setQuickCapture(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter") void handleQuickCapture(); }}
            />
            <button
              type="button"
              className="res-lib-upload-submit"
              onClick={() => void handleQuickCapture()}
              disabled={!quickCapture.trim() || quickCapturing}
            >
              {quickCapturing ? "记录中..." : "快速记录"}
            </button>
          </div>
        )}
      </div>

      {/* Template picker overlay */}
      {templateModalOpen && (
        <div className="res-lib-detail-overlay" onClick={() => setTemplateModalOpen(false)} role="button" tabIndex={0} onKeyDown={(e) => e.key === "Escape" && setTemplateModalOpen(false)}>
          <div className="res-lib-detail" style={{ maxWidth: 620 }} onClick={(e) => e.stopPropagation()}>
            <div className="res-lib-detail-header">
              <strong>从模板新建资源</strong>
              <button className="res-lib-detail-close" onClick={() => setTemplateModalOpen(false)} type="button">✕</button>
            </div>
            <div className="res-lib-detail-body">
              {templates.length === 0 ? (
                <p className="res-lib-empty">暂无模板</p>
              ) : (
                <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  {templates.map((t) => (
                    <div key={t.id} style={{ display: "flex", gap: 8, alignItems: "stretch" }}>
                      <button
                        type="button"
                        onClick={() => handleUseTemplate(t)}
                        style={{ flex: 1, textAlign: "left", border: "1px solid var(--border-primary)", borderRadius: 8, padding: 12, background: "var(--bg-card)", color: "var(--text-primary)", cursor: "pointer" }}
                      >
                        <div style={{ fontWeight: 600, marginBottom: 4 }}>
                          {t.name}
                          {!t.builtin && <span className="res-lib-card-meta" style={{ marginLeft: 6 }}>（自定义）</span>}
                        </div>
                        <div className="res-lib-card-meta">{t.description || "自定义学习技能"}</div>
                      </button>
                      {!t.builtin && (
                        <button type="button" className="res-lib-delete" style={{ color: "#ef4444" }} onClick={() => void deleteSkill(t.id)}>删除</button>
                      )}
                    </div>
                  ))}
                </div>
              )}
              <div style={{ marginTop: 12 }}>
                {skillForm ? (
                  <div style={{ border: "1px solid var(--border-primary)", borderRadius: 8, padding: 10 }}>
                    <input className="res-lib-search" style={{ width: "100%", marginBottom: 6 }} placeholder="技能名称，如：周测冲刺" value={skillForm.name} onChange={(e) => setSkillForm({ ...skillForm, name: e.target.value })} />
                    <input className="res-lib-search" style={{ width: "100%", marginBottom: 6 }} placeholder="一句话说明（可选）" value={skillForm.description} onChange={(e) => setSkillForm({ ...skillForm, description: e.target.value })} />
                    <textarea rows={5} style={{ width: "100%" }} placeholder="笔记模板内容（支持 Markdown）" value={skillForm.content} onChange={(e) => setSkillForm({ ...skillForm, content: e.target.value })} />
                    <div style={{ marginTop: 6, display: "flex", gap: 8 }}>
                      <button type="button" className="res-lib-upload-submit" onClick={() => void createSkill()} disabled={skillSaving || !skillForm.name.trim()}>{skillSaving ? "保存中..." : "保存技能"}</button>
                      <button type="button" className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => setSkillForm(null)}>取消</button>
                    </div>
                  </div>
                ) : (
                  <button type="button" className="res-lib-delete" style={{ color: "#2563eb" }} onClick={() => setSkillForm({ name: "", description: "", content: "# 标题\n\n" })}>
                    + 新建自定义技能
                  </button>
                )}
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Template new-resource editor overlay */}
      {templateNew && (
        <div className="res-lib-detail-overlay" onClick={() => setTemplateNew(null)} role="button" tabIndex={0} onKeyDown={(e) => e.key === "Escape" && setTemplateNew(null)}>
          <div className="res-lib-detail" style={{ maxWidth: 820 }} onClick={(e) => e.stopPropagation()}>
            <div className="res-lib-detail-header">
              <strong>新建资源（来自模板）</strong>
              <button className="res-lib-detail-close" onClick={() => setTemplateNew(null)} type="button">✕</button>
            </div>
            <div className="res-lib-detail-body">
              <div style={{ display: "flex", gap: 8, marginBottom: 8, flexWrap: "wrap" }}>
                <input
                  placeholder="资源标题"
                  value={templateNew.title}
                  onChange={(e) => setTemplateNew({ ...templateNew, title: e.target.value })}
                  style={{ flex: 1, minWidth: 180 }}
                />
                <input
                  placeholder="目录（可选）"
                  value={templateNew.folder}
                  onChange={(e) => setTemplateNew({ ...templateNew, folder: e.target.value })}
                  style={{ width: 160 }}
                />
              </div>
              <textarea
                value={templateNew.content}
                onChange={(e) => setTemplateNew({ ...templateNew, content: e.target.value })}
                rows={14}
                style={{ width: "100%", fontSize: 13, fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace" }}
              />
              <div style={{ marginTop: 8 }}>
                <button className="btn-primary" onClick={() => void handleSaveTemplateResource()} disabled={templateSaving || !templateNew.title.trim()} type="button">
                  {templateSaving ? "创建中..." : "创建资源"}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
