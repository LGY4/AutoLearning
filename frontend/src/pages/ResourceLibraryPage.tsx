import { useState, useEffect, useCallback, useRef } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import rehypeSanitize from "rehype-sanitize";
import { apiGet, apiDelete, apiPatch, apiPost, apiPostForm } from "../api/client";
import { useAppContext } from "../context/AppContext";
import { useTaskPolling } from "../hooks/useTaskPolling";
import { Spinner } from "../components/common/Spinner";
import { ResourceRenderer } from "../components/resource/ResourceRenderer";
import { LibraryAssistantPanel } from "../components/resource/LibraryAssistantPanel";
import type { LearningResource } from "../types/baseline";

interface ResourceItem {
  resource_id: string;
  title: string;
  resource_type: string;
  knowledge_point: string;
  difficulty: string;
  quality_score: number;
  status: string;
  created_at: string | null;
  updated_at?: string | null;
  current_version?: number;
  content_preview?: string;
  tags?: string[];
  generated_by?: string | null;
  source_type?: string;
  source_origin?: string | null;
  workflow_id?: string | null;
  deleted_at?: string | null;
  folder?: string;
  favorite?: boolean;
  pinned?: boolean;
}

interface QuestionItem {
  id: string;
  knowledge_point: string;
  question_type: string;
  stem: string;
  difficulty_level: string;
  subject: string;
  tags: string[];
  options?: unknown;
  answer?: unknown;
  explanation?: string | null;
}

interface WrongQuestion {
  question_id: string;
  knowledge_point: string;
  question_type: string;
  stem: string;
  options?: unknown;
  answer?: unknown;
  explanation?: string | null;
  difficulty_level: string;
  subject: string;
  wrong_count: number;
  last_submitted: string | null;
}

interface LibraryData {
  total: number;
  page: number;
  resources: ResourceItem[];
  stats?: {
    total: number;
    by_type: Record<string, number>;
    by_status: Record<string, number>;
    by_tag?: Record<string, number>;
    by_source?: Record<string, number>;
    favorites?: number;
  };
}

interface FolderInfo {
  name: string;
  count: number;
}

interface ResourceTemplate {
  id: string;
  name: string;
  description: string;
  resource_type: string;
  content: string;
}

interface UploadPreview {
  filename: string;
  size: number;
  parse_status: string;
  parse_error: string | null;
  char_count: number;
  content_preview: string;
}

interface ResourceUsage {
  resource_id: string;
  knowledge_point: string;
  usage: Record<string, number>;
  learning_records: { count: number; avg_score: number | null };
  question_count: number;
}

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

interface AssistantResponse {
  action: string;
  reply: string;
  results?: AssistantResource[];
  suggestions?: Array<{ resource_id: string; title: string; tags: string[] }>;
  suggested_tags?: string[];
  overview?: {
    total: number;
    by_status: Record<string, number>;
    by_type: Record<string, number>;
    by_source: Record<string, number>;
    low_quality_count: number;
    low_quality: AssistantResource[];
    duplicate_groups: number;
    duplicates: AssistantResource[][];
  };
}

interface QuestionBankData {
  total: number;
  page: number;
  questions: QuestionItem[];
}

const TYPE_LABELS: Record<string, string> = {
  document: "文档",
  quiz: "题目",
  mindmap: "思维导图",
  video: "视频",
  animation: "动画",
  code_case: "代码",
  reading: "阅读",
  flowchart: "流程图",
  ppt: "PPT",
};

const STATUS_LABELS: Record<string, string> = {
  draft: "草稿",
  generating: "生成中",
  generated: "已生成",
  reviewing: "审核中",
  published: "已发布",
  archived: "已归档",
  failed: "失败",
  deleted: "已删除",
};

const DIFFICULTY_LABELS: Record<string, string> = {
  beginner: "入门",
  easy: "简单",
  medium: "中等",
  hard: "困难",
  "1": "入门",
  "2": "中等",
  "3": "困难",
};

const QTYPE_LABELS: Record<string, string> = {
  choice: "选择题",
  blank: "填空题",
  short_answer: "简答题",
  programming: "编程题",
  case_analysis: "案例分析",
};

const SOURCE_LABELS: Record<string, string> = {
  generated: "系统生成",
  upload: "导入",
  manual: "手动",
  bilibili: "B站",
};

const STATUS_ACTIONS: Record<string, Array<{ label: string; target: string; color?: string }>> = {
  draft: [
    { label: "提交审核", target: "reviewing", color: "#d97706" },
    { label: "发布", target: "published", color: "#16a34a" },
  ],
  generated: [
    { label: "提交审核", target: "reviewing", color: "#d97706" },
    { label: "发布", target: "published", color: "#16a34a" },
  ],
  reviewing: [
    { label: "发布", target: "published", color: "#16a34a" },
    { label: "归档", target: "archived" },
  ],
  published: [
    { label: "归档", target: "archived" },
  ],
  archived: [
    { label: "重新发布", target: "published", color: "#16a34a" },
  ],
  failed: [
    { label: "重新发布", target: "published", color: "#16a34a" },
  ],
};

type Tab = "resources" | "questions" | "answers" | "bilibili" | "knowledge" | "workflows" | "wrong" | "trash" | "audit";

function highlightText(text: string, keyword: string) {
  const kw = keyword.trim();
  if (!kw) return text;
  const idx = text.toLowerCase().indexOf(kw.toLowerCase());
  if (idx < 0) return text;
  return (
    <>
      {text.slice(0, idx)}
      <mark style={{ background: "rgba(250,204,21,0.45)", color: "inherit" }}>{text.slice(idx, idx + kw.length)}</mark>
      {text.slice(idx + kw.length)}
    </>
  );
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

export function ResourceLibraryPage() {
  const { state } = useAppContext();
  const userId = state.user?.id;
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();

  const [tab, setTab] = useState<Tab>("resources");
  const [resources, setResources] = useState<LibraryData>({ total: 0, page: 1, resources: [] });
  const [questions, setQuestions] = useState<QuestionBankData>({ total: 0, page: 1, questions: [] });
  const [answers, setAnswers] = useState<Array<{ id: string; question_id: string; user_answer: unknown; is_correct: boolean; score: number | null; grading_method: string; time_spent_seconds: number | null; submitted_at: string | null }>>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [filterType, setFilterType] = useState("");
  const [keyword, setKeyword] = useState("");
  const [filterStatus, setFilterStatus] = useState("");
  const [filterDifficulty, setFilterDifficulty] = useState("");
  const [filterSource, setFilterSource] = useState("");
  const [filterFolder, setFilterFolder] = useState("");
  const [filterFavorite, setFilterFavorite] = useState("");
  const [folders, setFolders] = useState<FolderInfo[]>([]);
  const [detailFolder, setDetailFolder] = useState("");
  const [batchFolder, setBatchFolder] = useState("");
  const [showCreate, setShowCreate] = useState(false);
  const [createTab, setCreateTab] = useState<"upload" | "ai" | "ppt" | "template" | "quick">("upload");
  const [showMoreFilters, setShowMoreFilters] = useState(false);
  const [moreTabsOpen, setMoreTabsOpen] = useState(false);
  const [openMenuId, setOpenMenuId] = useState<string | null>(null);
  const [showAssistant, setShowAssistant] = useState<boolean>(() => {
    try { return localStorage.getItem("res_assistant_open") === "1"; } catch { return false; }
  });
  const [workflowFilter, setWorkflowFilter] = useState("");
  const [batchTag, setBatchTag] = useState("");
  const [detailQuality, setDetailQuality] = useState("");
  const [sortBy, setSortBy] = useState("created_at_desc");
  const [versions, setVersions] = useState<{
    resource_id?: string;
    title: string;
    current_version: number;
    versions: Array<{ version_no: number; status: string; model_name: string | null; char_count: number; preview: string; content: string; created_at: string | null }>;
  } | null>(null);
  const [versionDiff, setVersionDiff] = useState<string | null>(null);
  const [versionsLoading, setVersionsLoading] = useState(false);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [tagFilter, setTagFilter] = useState("");
  const [tagEdit, setTagEdit] = useState<{ id: string; value: string } | null>(null);
  const [subjectInput, setSubjectInput] = useState("");
  const [subjectFilter, setSubjectFilter] = useState("");
  const [workflows, setWorkflows] = useState<Array<{
    workflow_id: string; status: string; current_agent: string | null; task_count: number;
    created_at: string | null; subject: string | null; knowledge_point: string | null;
    difficulty?: string | null; resource_types?: string[] | null; error?: string | null;
  }>>([]);
  const [workflowCheckpoints, setWorkflowCheckpoints] = useState<{
    workflow_id: string; enabled: boolean; count: number;
    checkpoints: Array<{ checkpoint_id?: string | null; step: number | null; source?: string | null; ts?: string | null; intent: string | null; completed_steps?: string[]; errors?: number; next?: string[] }>;
  } | null>(null);
  const [workflowCpLoading, setWorkflowCpLoading] = useState(false);
  const [expandedQuestionId, setExpandedQuestionId] = useState<string | null>(null);
  const [wrongQuestions, setWrongQuestions] = useState<WrongQuestion[]>([]);
  const [qGenKp, setQGenKp] = useState("");
  const [qGenLoading, setQGenLoading] = useState(false);
  const [pptKp, setPptKp] = useState("");
  const [pptSubject, setPptSubject] = useState("数据结构");
  const [pptLoading, setPptLoading] = useState(false);
  const [genKp, setGenKp] = useState("");
  const [genSubject, setGenSubject] = useState("数据结构");
  const [genType, setGenType] = useState("document");
  const [genLoading, setGenLoading] = useState(false);
  const [qGenSubject, setQGenSubject] = useState("数据结构");
  const [qGenLevel, setQGenLevel] = useState("beginner");
  const [editContent, setEditContent] = useState<{ id: string; value: string } | null>(null);
  const [editTitle, setEditTitle] = useState("");
  const [editContentLoading, setEditContentLoading] = useState(false);
  const [editPreview, setEditPreview] = useState(false);
  const [editServerValue, setEditServerValue] = useState("");
  const [editDraftInfo, setEditDraftInfo] = useState<string | null>(null);
  const [editExistingTags, setEditExistingTags] = useState<string[]>([]);
  const [editorAiLoading, setEditorAiLoading] = useState<string | null>(null);
  const [editorAiResult, setEditorAiResult] = useState<{ type: string; text: string; tags?: string[] } | null>(null);
  const [todaySummary, setTodaySummary] = useState<{ due_now: number; new_available: number } | null>(null);
  const [lastOpened, setLastOpened] = useState<{ id: string; title: string; ts: string } | null>(() => {
    try {
      const raw = localStorage.getItem("res_last_opened_v1");
      return raw ? JSON.parse(raw) : null;
    } catch {
      return null;
    }
  });
  const [quickCapture, setQuickCapture] = useState("");
  const [quickCapturing, setQuickCapturing] = useState(false);
  const [templates, setTemplates] = useState<ResourceTemplate[]>([]);
  const [templateModalOpen, setTemplateModalOpen] = useState(false);
  const [templateNew, setTemplateNew] = useState<{ templateId: string; type: string; title: string; content: string; folder: string } | null>(null);
  const [templateSaving, setTemplateSaving] = useState(false);
  const [editQ, setEditQ] = useState<{ id: string; stem: string; answer: string; explanation: string } | null>(null);

  // Bilibili search
  const [biliKeyword, setBiliKeyword] = useState("");
  const [biliResults, setBiliResults] = useState<{ total: number; results: Array<{ bvid: string; title: string; author: string; play: number; duration: string; url: string; pic: string }> } | null>(null);

  // Resource detail
  const [selectedResource, setSelectedResource] = useState<LearningResource | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);

  // Upload
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploadTitle, setUploadTitle] = useState("");
  const [uploading, setUploading] = useState(false);
  const [uploadPreview, setUploadPreview] = useState<UploadPreview | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);

  // Recycle bin
  const [trashItems, setTrashItems] = useState<ResourceItem[]>([]);
  const [trashLoading, setTrashLoading] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [rerunLoadingId, setRerunLoadingId] = useState<string | null>(null);

  // Library assistant (detail panel) state
  const [detailAiReply, setDetailAiReply] = useState<string | null>(null);
  const [detailAiLoading, setDetailAiLoading] = useState(false);
  const [resourceUsage, setResourceUsage] = useState<ResourceUsage | null>(null);
  const [deriveLoading, setDeriveLoading] = useState<string | null>(null);
  const [shareLink, setShareLink] = useState<string | null>(null);
  const [shareExpiresDays, setShareExpiresDays] = useState("30");
  const [lastBatch, setLastBatch] = useState<{ action: string; items: Array<{ id: string; status: string }> } | null>(null);
  const [batchImporting, setBatchImporting] = useState(false);
  const [importResults, setImportResults] = useState<Array<{ file: File; title: string; ok: boolean; error?: string }>>([]);
  const [auditLogs, setAuditLogs] = useState<Array<{ action: string; detail: Record<string, unknown>; created_at: string | null }>>([]);

  const rememberResource = useCallback((id: string, title: string) => {
    const rec = { id, title, ts: new Date().toISOString() };
    setLastOpened(rec);
    try {
      localStorage.setItem("res_last_opened_v1", JSON.stringify(rec));
    } catch { /* ignore */ }
  }, []);

  useEffect(() => {
    if (tab !== "resources" || !userId) return;
    apiGet<{ stats: { due_now?: number; new_available?: number } }>("/reviews/summary")
      .then((d) => setTodaySummary({ due_now: d.stats?.due_now ?? 0, new_available: d.stats?.new_available ?? 0 }))
      .catch(() => setTodaySummary(null));
  }, [tab, userId]);

  const handleResourceClick = async (resourceId: string) => {
    setDetailLoading(true);
    setDetailAiReply(null);
    setResourceUsage(null);
    setShareLink(null);
    try {
      const data = await apiGet<LearningResource>(`/resources/${resourceId}`);
      setSelectedResource(data);
      rememberResource(resourceId, data.title);
      setDetailQuality(String(Math.round((data.quality_score ?? 0) * 100)));
      setDetailFolder(String((data.metadata as Record<string, unknown> | undefined)?.folder || ""));
      const token = (data.metadata as Record<string, unknown> | undefined)?.share_token;
      if (typeof token === "string" && token) {
        setShareLink(`${window.location.origin}/share/${token}`);
      }
      apiGet<ResourceUsage>(`/resources/${resourceId}/usage`).then(setResourceUsage).catch(() => setResourceUsage(null));
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载资源详情失败");
    } finally {
      setDetailLoading(false);
    }
  };

  const handleDerive = async (type: string) => {
    if (!selectedResource || deriveLoading) return;
    setDeriveLoading(type);
    setNotice(null);
    try {
      const created = await apiPost<LearningResource[]>(`/resources/${selectedResource.resource_id}/derive`, {
        resource_types: [type],
        difficulty: selectedResource.difficulty,
      });
      setNotice(`已由此资源派生 ${created.length} 个「${TYPE_LABELS[type] || type}」资源，可在资源库查看。`);
      loadResources(resources.page);
      apiGet<ResourceUsage>(`/resources/${selectedResource.resource_id}/usage`).then(setResourceUsage).catch(() => {});
    } catch (e) {
      setError(e instanceof Error ? e.message : "派生生成失败");
    } finally {
      setDeriveLoading(null);
    }
  };

  const handleShare = async () => {
    if (!selectedResource) return;
    try {
      const days = shareExpiresDays === "0" ? null : Number(shareExpiresDays);
      const res = await apiPost<{ share_token: string; path: string; expires_at?: string | null }>(`/resources/${selectedResource.resource_id}/share`, { expires_days: days });
      setShareLink(`${window.location.origin}/share/${res.share_token}`);
      setNotice(res.expires_at ? `已生成只读分享链接（有效期至 ${new Date(res.expires_at).toLocaleDateString()}）` : "已生成永久只读分享链接");
    } catch (e) {
      setError(e instanceof Error ? e.message : "生成分享链接失败");
    }
  };

  const handleUnshare = async () => {
    if (!selectedResource) return;
    try {
      await apiDelete(`/resources/${selectedResource.resource_id}/share`);
      setShareLink(null);
      setNotice("已取消分享");
    } catch (e) {
      setError(e instanceof Error ? e.message : "取消分享失败");
    }
  };

  const handleDetailSummary = async () => {
    if (!selectedResource) return;
    setDetailAiLoading(true);
    setDetailAiReply(null);
    try {
      const resp = await apiPost<AssistantResponse>("/resources/assistant", {
        message: "总结这个资源",
        resource_ids: [selectedResource.resource_id],
      });
      setDetailAiReply(resp.reply);
    } catch (e) {
      setDetailAiReply(e instanceof Error ? e.message : "AI 总结失败");
    } finally {
      setDetailAiLoading(false);
    }
  };

  const handleSaveQuality = async () => {
    if (!selectedResource) return;
    const pct = Number(detailQuality);
    if (Number.isNaN(pct) || pct < 0 || pct > 100) {
      setError("质量分需为 0-100 的数字");
      return;
    }
    try {
      const updated = await apiPatch<LearningResource>(`/resources/library/${selectedResource.resource_id}`, {
        quality_score: pct / 100,
      });
      setSelectedResource(updated);
      setNotice("质量分已更新");
      loadResources(resources.page);
    } catch (e) {
      setError(e instanceof Error ? e.message : "质量分更新失败");
    }
  };

  const handleSaveFolder = async () => {
    if (!selectedResource) return;
    try {
      const updated = await apiPatch<LearningResource>(`/resources/library/${selectedResource.resource_id}`, {
        folder: detailFolder.trim(),
      });
      setSelectedResource(updated);
      setDetailFolder(String((updated.metadata as Record<string, unknown> | undefined)?.folder || ""));
      setNotice("目录已更新");
      loadResources(resources.page);
    } catch (e) {
      setError(e instanceof Error ? e.message : "目录更新失败");
    }
  };

  const handleToggleFavorite = async (r: ResourceItem) => {
    try {
      await apiPatch(`/resources/library/${r.resource_id}`, { favorite: !r.favorite });
      loadResources(resources.page);
    } catch (e) {
      setError(e instanceof Error ? e.message : "收藏操作失败");
    }
  };

  const handleTogglePinned = async (r: ResourceItem) => {
    try {
      await apiPatch(`/resources/library/${r.resource_id}`, { pinned: !r.pinned });
      loadResources(resources.page);
    } catch (e) {
      setError(e instanceof Error ? e.message : "置顶操作失败");
    }
  };

  const handleRenameFolder = async () => {
    if (!filterFolder || filterFolder === "__none__") return;
    const next = window.prompt("新的目录名称", filterFolder);
    if (!next || !next.trim() || next.trim() === filterFolder) return;
    try {
      await apiPost("/resources/folders/rename", { old_name: filterFolder, new_name: next.trim() });
      setNotice(`目录已重命名为「${next.trim()}」`);
      setFilterFolder(next.trim());
      await loadFolders();
      loadResources(1);
    } catch (e) {
      setError(e instanceof Error ? e.message : "目录重命名失败");
    }
  };

  const handleDeleteFolder = async () => {
    if (!filterFolder || filterFolder === "__none__") return;
    if (!window.confirm(`删除目录「${filterFolder}」？其中的资源会变为未分组（不会删除资源）。`)) return;
    try {
      await apiDelete(`/resources/folders/${encodeURIComponent(filterFolder)}`);
      setNotice("目录已删除，资源已移出目录");
      setFilterFolder("");
      await loadFolders();
      loadResources(1);
    } catch (e) {
      setError(e instanceof Error ? e.message : "目录删除失败");
    }
  };

  const handleRestoreVersion = async (resourceId: string, versionNo: number) => {
    if (!window.confirm(`回滚到 v${versionNo}？当前内容会作为新版本保留，历史不会丢失。`)) return;
    try {
      await apiPost(`/resources/${resourceId}/versions/${versionNo}/restore`, {});
      setVersions(null);
      setVersionDiff(null);
      setNotice(`已回滚到 v${versionNo}（保存为新版本）`);
      loadResources(resources.page);
    } catch (e) {
      setError(e instanceof Error ? e.message : "版本回滚失败");
    }
  };

  const openTemplates = async () => {
    try {
      if (templates.length === 0) {
        const data = await apiGet<ResourceTemplate[]>("/resources/templates");
        setTemplates(data || []);
      }
      setTemplateModalOpen(true);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载模板失败");
    }
  };

  const handleUseTemplate = (t: ResourceTemplate) => {
    setTemplateModalOpen(false);
    setTemplateNew({ templateId: t.id, type: t.resource_type, title: "", content: t.content, folder: filterFolder && filterFolder !== "__none__" ? filterFolder : "" });
  };

  const handleSaveTemplateResource = async () => {
    if (!templateNew || !templateNew.title.trim()) {
      setError("请输入标题");
      return;
    }
    setTemplateSaving(true);
    setError(null);
    try {
      await apiPost<LearningResource>("/resources/manual", {
        title: templateNew.title.trim(),
        content: templateNew.content,
        resource_type: templateNew.type,
        folder: templateNew.folder.trim(),
      });
      setTemplateNew(null);
      setNotice("已从模板创建资源");
      loadResources(1);
    } catch (e) {
      setError(e instanceof Error ? e.message : "创建失败");
    } finally {
      setTemplateSaving(false);
    }
  };

  const handlePreviewUpload = async () => {
    if (!uploadFile) return;
    setPreviewLoading(true);
    setUploadPreview(null);
    setError(null);
    try {
      const formData = new FormData();
      formData.append("file", uploadFile);
      const preview = await apiPostForm<UploadPreview>("/resources/upload/preview", formData);
      setUploadPreview(preview);
    } catch (e) {
      setError(e instanceof Error ? e.message : "解析预览失败");
    } finally {
      setPreviewLoading(false);
    }
  };

  const handleUpload = async () => {
    if (!uploadFile || !uploadTitle.trim() || !userId) return;
    setUploading(true);
    setError(null);
    try {
      const formData = new FormData();
      formData.append("user_id", userId);
      formData.append("title", uploadTitle.trim());
      formData.append("resource_type", "document");
      formData.append("file", uploadFile);
      await apiPostForm("/resources/upload", formData);
      setUploadFile(null);
      setUploadTitle("");
      setUploadPreview(null);
      loadResources();
    } catch (e) {
      setError(e instanceof Error ? e.message : "上传失败");
    } finally {
      setUploading(false);
    }
  };

  const uploadSingleFile = async (file: File, title: string) => {
    const formData = new FormData();
    formData.append("title", title);
    formData.append("resource_type", "document");
    formData.append("file", file);
    await apiPostForm("/resources/upload", formData);
  };

  const handleBatchImport = async (fileList: FileList | null) => {
    const files = Array.from(fileList || []);
    if (files.length === 0) return;
    setBatchImporting(true);
    setError(null);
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
    loadResources(1);
  };

  const retryImportItem = async (idx: number) => {
    const item = importResults[idx];
    if (!item) return;
    try {
      await uploadSingleFile(item.file, item.title);
      setImportResults((prev) => prev.map((r, i) => (i === idx ? { ...r, ok: true, error: undefined } : r)));
      loadResources(1);
    } catch (e) {
      setImportResults((prev) => prev.map((r, i) => (i === idx ? { ...r, ok: false, error: e instanceof Error ? e.message : "上传失败" } : r)));
    }
  };

  const handleRestoreResource = async (id: string) => {
    try {
      await apiPost(`/resources/library/${id}/restore`, {});
      setNotice("已恢复到资源库。");
      await loadTrash();
    } catch (e) {
      setError(e instanceof Error ? e.message : "恢复失败");
    }
  };

  const handlePermanentDelete = async (id: string, title: string) => {
    if (!window.confirm(`确定永久删除「${title}」？此操作不可恢复。`)) return;
    try {
      await apiDelete(`/resources/library/${id}/permanent`);
      await loadTrash();
    } catch (e) {
      setError(e instanceof Error ? e.message : "永久删除失败");
    }
  };

  const loadFolders = useCallback(async () => {
    try {
      const data = await apiGet<{ folders: FolderInfo[]; ungrouped: number }>("/resources/folders");
      setFolders(data.folders || []);
    } catch { /* ignore */ }
  }, []);

  const loadResources = useCallback(async (page = 1) => {
    if (!userId) return;
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams({ page: String(page), page_size: "15" });
      if (filterType) params.set("resource_type", filterType);
      if (keyword) params.set("keyword", keyword);
      if (filterStatus) params.set("status", filterStatus);
      if (filterDifficulty) params.set("difficulty", filterDifficulty);
      if (sortBy) params.set("sort", sortBy);
      if (tagFilter) params.set("tag", tagFilter);
      if (subjectFilter) params.set("subject", subjectFilter);
      if (filterSource) params.set("source", filterSource);
      if (workflowFilter) params.set("workflow_id", workflowFilter);
      if (filterFolder) params.set("folder", filterFolder);
      if (filterFavorite) params.set("favorite", filterFavorite);
      const data = await apiGet<LibraryData>(`/resources/library?${params}`);
      setResources(data);
      void loadFolders();
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载资源失败");
    } finally { setLoading(false); }
  }, [userId, filterType, keyword, filterStatus, filterDifficulty, sortBy, tagFilter, subjectFilter, filterSource, workflowFilter, filterFolder, filterFavorite, loadFolders]);

  // Celery task polling for quick resource generation
  const { startPolling: startGeneratePolling } = useTaskPolling({
    endpoint: "/resources/tasks",
    intervalMs: 2000,
    maxAttempts: 90,
    onDone: () => {
      setGenLoading(false);
      setGenKp("");
      void loadResources(1);
    },
    onError: (msg) => {
      setGenLoading(false);
      setError(msg === "任务超时" ? "生成超时，请稍后在资源库查看" : (msg || "生成资源失败"));
    },
  });

  const loadQuestions = useCallback(async (page = 1) => {
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams({ page: String(page), page_size: "15" });
      if (filterType) params.set("question_type", filterType);
      if (keyword) params.set("knowledge_point", keyword);
      const data = await apiGet<QuestionBankData>(`/resources/questions/list?${params}`);
      setQuestions(data);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载题库失败");
    } finally { setLoading(false); }
  }, [filterType, keyword]);

  const loadAnswers = useCallback(async () => {
    if (!userId) return;
    setLoading(true);
    setError(null);
    try {
      const data = await apiGet<Array<{ id: string; question_id: string; user_answer: unknown; is_correct: boolean; score: number | null; grading_method: string; time_spent_seconds: number | null; submitted_at: string | null }>>("/resources/answers");
      setAnswers(data);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载答题记录失败");
    } finally { setLoading(false); }
  }, [userId]);

  const loadWorkflows = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await apiGet<Array<{
        workflow_id: string; status: string; current_agent: string | null; task_count: number;
        created_at: string | null; subject: string | null; knowledge_point: string | null;
      }>>("/agent-workflows");
      setWorkflows(data || []);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载生成记录失败");
    } finally { setLoading(false); }
  }, []);

  const loadWrongQuestions = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await apiGet<WrongQuestion[]>("/resources/wrong-questions");
      setWrongQuestions(data || []);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载错题本失败");
    } finally { setLoading(false); }
  }, []);

  const loadTrash = useCallback(async () => {
    setTrashLoading(true);
    setError(null);
    try {
      const data = await apiGet<{ total: number; resources: ResourceItem[] }>("/resources/library/trash");
      setTrashItems(data.resources || []);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载回收站失败");
    } finally {
      setTrashLoading(false);
    }
  }, []);

  const loadAuditLogs = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await apiGet<Array<{ action: string; detail: Record<string, unknown>; created_at: string | null }>>("/system/audit-logs?limit=50");
      setAuditLogs(data || []);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载操作日志失败");
    } finally {
      setLoading(false);
    }
  }, []);

  const handleRerunWorkflow = useCallback(async (id: string) => {
    setRerunLoadingId(id);
    setError(null);
    setNotice(null);
    try {
      const res = await apiPost<{ celery_task_id: string; message?: string }>(`/agent-workflows/${id}/rerun`, {});
      setNotice(`已提交重新生成任务 ${res.celery_task_id.slice(0, 8)}…，完成后可在资源库查看。`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "重新生成失败");
    } finally {
      setRerunLoadingId(null);
    }
  }, []);

  useEffect(() => {
    setFilterType("");
    setKeyword("");
    setFilterStatus("");
    setFilterDifficulty("");
    setFilterSource("");
    setFilterFolder("");
    setFilterFavorite("");
    setWorkflowFilter("");
    setBatchTag("");
    setBatchFolder("");
    setSortBy("created_at_desc");
    setSelectedIds([]);
    setTagFilter("");
    setTagEdit(null);
    setSubjectInput("");
    setSubjectFilter("");
    if (tab === "questions") loadQuestions();
    else if (tab === "answers") loadAnswers();
    else if (tab === "workflows") loadWorkflows();
    else if (tab === "wrong") loadWrongQuestions();
    else if (tab === "trash") loadTrash();
    else if (tab === "audit") loadAuditLogs();
  }, [tab]);

  useEffect(() => {
    if (tab === "resources" && userId) loadResources(1);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, filterType, filterStatus, filterDifficulty, filterSource, filterFolder, filterFavorite, sortBy, userId]);

  useEffect(() => {
    try { localStorage.setItem("res_assistant_open", showAssistant ? "1" : "0"); } catch { /* ignore */ }
  }, [showAssistant]);

  const handleDeleteResource = async (id: string) => {
    if (!userId) return;
    try {
      await apiDelete(`/resources/library/${id}`);
      loadResources(resources.page);
    } catch (e) {
      setError(e instanceof Error ? e.message : "删除失败");
    }
  };

  const handleDeleteQuestion = async (id: string) => {
    try {
      await apiDelete(`/resources/questions/${id}`);
      setQuestions((prev) => ({ ...prev, questions: prev.questions.filter((q) => q.id !== id), total: prev.total - 1 }));
    } catch (e) {
      setError(e instanceof Error ? e.message : "删除失败");
    }
  };

  const handleStatusChange = async (id: string, status: string) => {
    try {
      await apiPatch(`/resources/library/${id}`, { status });
      loadResources(resources.page);
    } catch (e) {
      setError(e instanceof Error ? e.message : "状态更新失败");
    }
  };

  const handleExport = async (id: string, format: string) => {
    try {
      const res = await fetch(`/api/v1/resources/${id}/export?format=${format}`, {
        headers: { Authorization: `Bearer ${localStorage.getItem("autolearning_access_token") || ""}` },
      });
      if (!res.ok) throw new Error("导出失败");
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      const cd = res.headers.get("content-disposition") || "";
      const m = cd.match(/filename\*=UTF-8''([^;]+)/);
      a.download = m ? decodeURIComponent(m[1]) : `resource.${format}`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (e) {
      setError(e instanceof Error ? e.message : "导出失败");
    }
  };

  const handleShowVersions = async (id: string) => {
    setVersionsLoading(true);
    setVersionDiff(null);
    try {
      const data = await apiGet<{
        resource_id?: string;
        title: string;
        current_version: number;
        versions: Array<{ version_no: number; status: string; model_name: string | null; char_count: number; preview: string; content: string; created_at: string | null }>;
      }>(`/resources/${id}/versions`);
      setVersions({ resource_id: data.resource_id || id, ...data });
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载版本失败");
    } finally {
      setVersionsLoading(false);
    }
  };

  const handleDiffVersions = async (resourceId: string, fromV: number, toV: number) => {
    if (!resourceId) return;
    try {
      const data = await apiGet<{ diff: string; added: number; removed: number; from_version: number; to_version: number }>(
        `/resources/${resourceId}/versions/diff?from_version=${fromV}&to_version=${toV}`
      );
      setVersionDiff(`+${data.added} / -${data.removed}\n\n${data.diff || "(无内容差异)"}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "版本对比失败");
    }
  };

  const handleRegenerate = async (id: string) => {
    setLoading(true);
    setError(null);
    try {
      await apiPost(`/resources/${id}/regenerate`, {});
      loadResources(resources.page);
    } catch (e) {
      setError(e instanceof Error ? e.message : "重新生成失败");
    } finally {
      setLoading(false);
    }
  };

  const toggleSelect = (id: string) => {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  const handleBatch = async (action: string, tag?: string, folderParam?: string) => {
    if (selectedIds.length === 0) return;
    if (action === "add_tag" && !(tag || "").trim()) {
      setError("请输入要添加的标签");
      return;
    }
    const undoable = action === "publish" || action === "archive" || action === "delete";
    const before = resources.resources
      .filter((r) => selectedIds.includes(r.resource_id))
      .map((r) => ({ id: r.resource_id, status: r.status }));
    setLoading(true);
    setError(null);
    try {
      const body: Record<string, unknown> = { resource_ids: selectedIds, action };
      if (action === "add_tag") body.tag = (tag || "").trim();
      if (action === "move_folder") body.folder = (folderParam || "").trim();
      const res = await apiPost<{ affected: number; requested: number }>("/resources/library/batch", body);
      setNotice(`批量操作完成：影响 ${res.affected}/${res.requested} 项${undoable ? "（可撤销）" : ""}`);
      setLastBatch(undoable && before.length > 0 ? { action, items: before } : null);
      setSelectedIds([]);
      setBatchTag("");
      setBatchFolder("");
      loadResources(resources.page);
    } catch (e) {
      setError(e instanceof Error ? e.message : "批量操作失败");
    } finally {
      setLoading(false);
    }
  };

  const handleUndoBatch = async () => {
    if (!lastBatch) return;
    setLoading(true);
    setError(null);
    try {
      let ok = 0;
      for (const item of lastBatch.items) {
        try {
          if (lastBatch.action === "delete") {
            await apiPost(`/resources/library/${item.id}/restore`, {});
            ok += 1;
          } else {
            await apiPatch(`/resources/library/${item.id}`, { status: item.status });
            ok += 1;
          }
        } catch { /* skip individual failures */ }
      }
      setNotice(`已撤销上次批量操作（恢复 ${ok}/${lastBatch.items.length} 项）`);
      setLastBatch(null);
      loadResources(resources.page);
    } catch (e) {
      setError(e instanceof Error ? e.message : "撤销失败");
    } finally {
      setLoading(false);
    }
  };

  const handleBatchExport = async () => {
    if (selectedIds.length === 0) return;
    try {
      const res = await fetch("/api/v1/resources/library/export-batch", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${localStorage.getItem("autolearning_access_token") || ""}`,
        },
        body: JSON.stringify({ resource_ids: selectedIds }),
      });
      if (!res.ok) throw new Error("批量导出失败");
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "resources.zip";
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (e) {
      setError(e instanceof Error ? e.message : "批量导出失败");
    }
  };

  const handleSaveTags = async () => {
    if (!tagEdit) return;
    const tags = tagEdit.value.split(/[,，]/).map((t) => t.trim()).filter(Boolean).slice(0, 20);
    try {
      await apiPatch(`/resources/library/${tagEdit.id}`, { tags });
      setTagEdit(null);
      loadResources(resources.page);
    } catch (e) {
      setError(e instanceof Error ? e.message : "保存标签失败");
    }
  };

  const showWorkflowCheckpoints = async (id: string) => {
    setWorkflowCpLoading(true);
    try {
      const data = await apiGet<{
        enabled: boolean;
        count: number;
        checkpoints: Array<{ checkpoint_id?: string | null; step: number | null; source?: string | null; ts?: string | null; intent: string | null; errors?: number; next?: string[] }>;
      }>(`/agent-workflows/${id}/checkpoints`);
      setWorkflowCheckpoints({ workflow_id: id, ...data });
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载快照失败");
    } finally {
      setWorkflowCpLoading(false);
    }
  };

  const handleGenerateQuestions = async () => {
    if (!qGenKp.trim()) return;
    setQGenLoading(true);
    setError(null);
    try {
      await apiPost("/resources/questions/generate", { knowledge_point: qGenKp.trim(), subject: qGenSubject.trim() || "通用", overall_level: qGenLevel });
      setQGenKp("");
      await loadQuestions();
    } catch (e) {
      setError(e instanceof Error ? e.message : "生成题目失败");
    } finally {
      setQGenLoading(false);
    }
  };

  const handleGeneratePPT = async () => {
    if (!pptKp.trim()) return;
    setPptLoading(true);
    setError(null);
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
      setError(e instanceof Error ? e.message : "PPT 生成失败");
    } finally {
      setPptLoading(false);
    }
  };

  const handleQuickGenerate = async () => {
    if (!genKp.trim() || !userId) return;
    setGenLoading(true);
    setError(null);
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
        await loadResources(1);
      }
    } catch (e) {
      setGenLoading(false);
      setError(e instanceof Error ? e.message : "生成资源失败");
    }
  };

  const startEditContent = async (id: string) => {
    try {
      const detail = await apiGet<LearningResource>(`/resources/${id}`);
      const serverValue = detail.content || "";
      setEditServerValue(serverValue);
      setEditTitle(detail.title || "");
      setEditPreview(false);
      setEditorAiResult(null);
      setEditExistingTags(((detail.metadata as Record<string, unknown> | undefined)?.tags as string[]) || []);
      rememberResource(id, detail.title);
      const draft = readDraft(id);
      if (draft && draft.content !== serverValue) {
        setEditContent({ id, value: draft.content });
        setEditDraftInfo(`已恢复本地草稿（${draft.savedAt} 自动保存）`);
      } else {
        setEditContent({ id, value: serverValue });
        setEditDraftInfo(null);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载资源内容失败");
    }
  };

  const handleEditorAi = async (action: string) => {
    if (!editContent || editorAiLoading) return;
    setEditorAiLoading(action);
    setEditorAiResult(null);
    try {
      const selection = (window.getSelection()?.toString() || "").trim();
      const res = await apiPost<{ action: string; result: string; tags?: string[] }>(`/resources/${editContent.id}/assistant-action`, {
        action,
        content: editContent.value,
        selection: selection || undefined,
      });
      if (action === "tags") {
        setEditorAiResult({ type: "tags", text: res.result, tags: res.tags || [] });
      } else {
        setEditorAiResult({ type: action, text: res.result });
      }
    } catch (e) {
      setEditorAiResult({ type: "error", text: e instanceof Error ? e.message : "AI 操作失败" });
    } finally {
      setEditorAiLoading(null);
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
      setNotice("标签已保存到资源");
      loadResources(resources.page);
    } catch (e) {
      setError(e instanceof Error ? e.message : "标签保存失败");
    }
  };

  const handleQuickCapture = async () => {
    const text = quickCapture.trim();
    if (!text) return;
    setQuickCapturing(true);
    setError(null);
    try {
      const firstLine = text.split("\n")[0].slice(0, 40);
      const title = firstLine || `随手记录 ${new Date().toLocaleString()}`;
      const created = await apiPost<LearningResource>("/resources/manual", {
        title,
        content: text,
        resource_type: "document",
        folder: filterFolder && filterFolder !== "__none__" ? filterFolder : "",
      });
      setQuickCapture("");
      setNotice("已创建草稿并打开编辑器，可继续编写");
      loadResources(resources.page);
      rememberResource(created.resource_id, created.title);
      await startEditContent(created.resource_id);
    } catch (e) {
      setError(e instanceof Error ? e.message : "快速记录失败");
    } finally {
      setQuickCapturing(false);
    }
  };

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

  const handleSaveContent = async () => {
    if (!editContent) return;
    const title = editTitle.trim();
    if (!title) {
      setError("标题不能为空");
      return;
    }
    setEditContentLoading(true);
    try {
      await apiPatch(`/resources/library/${editContent.id}`, { content: editContent.value, title });
      clearDraft(editContent.id);
      rememberResource(editContent.id, title);
      setEditContent(null);
      setEditDraftInfo(null);
      setNotice("已保存为新版本");
      await loadResources(resources.page);
    } catch (e) {
      setError(e instanceof Error ? e.message : "保存失败");
    } finally {
      setEditContentLoading(false);
    }
  };

  const queryOpenedRef = useRef(false);
  useEffect(() => {
    if (queryOpenedRef.current || !userId) return;
    const editId = searchParams.get("edit");
    const openId = searchParams.get("open");
    if (editId) {
      queryOpenedRef.current = true;
      void startEditContent(editId);
    } else if (openId) {
      queryOpenedRef.current = true;
      void handleResourceClick(openId);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [userId, searchParams]);

  const handleSaveQuestionEdit = async () => {
    if (!editQ) return;
    try {
      await apiPatch(`/resources/questions/${editQ.id}`, {
        stem: editQ.stem,
        answer: editQ.answer,
        explanation: editQ.explanation,
      });
      setEditQ(null);
      await loadQuestions();
    } catch (e) {
      setError(e instanceof Error ? e.message : "保存题目失败");
    }
  };

  const [videoPlayerUrl, setVideoPlayerUrl] = useState<string | null>(null);

  const handlePlayVideo = (videoId: string) => {
    setVideoPlayerUrl(`/api/v1/video/file/${videoId}`);
  };

  const handleBiliSearch = async () => {
    if (!biliKeyword.trim()) return;
    setLoading(true);
    setError(null);
    try {
      const data = await apiGet<{ total: number; results: Array<{ bvid: string; title: string; author: string; play: number; duration: string; url: string; pic: string }> }>(`/bilibili/search/${encodeURIComponent(biliKeyword)}?page_size=10`);
      setBiliResults(data);
    } catch (e) {
      setError(e instanceof Error ? e.message : "B站搜索失败");
    } finally { setLoading(false); }
  };

  return (
    <div className="res-lib">
      <h2>资源库</h2>

      <div className="res-lib-tabs">
        <button className={`res-lib-tab ${tab === "resources" ? "active" : ""}`} onClick={() => setTab("resources")} type="button">我的资源</button>
        <button className={`res-lib-tab ${tab === "questions" ? "active" : ""}`} onClick={() => setTab("questions")} type="button">题库</button>
        <button className={`res-lib-tab ${tab === "wrong" ? "active" : ""}`} onClick={() => setTab("wrong")} type="button">错题本</button>
        <button className={`res-lib-tab ${tab === "knowledge" ? "active" : ""}`} onClick={() => setTab("knowledge")} type="button">知识库</button>
        <div className="res-lib-more-wrap">
          <button
            type="button"
            className={`res-lib-tab ${["answers", "bilibili", "workflows", "trash", "audit"].includes(tab) ? "active" : ""}`}
            onClick={() => setMoreTabsOpen((v) => !v)}
          >
            {({ answers: "答题记录", bilibili: "B站视频", workflows: "生成记录", trash: "回收站", audit: "操作日志" } as Record<string, string>)[tab] || "更多"} ▾
          </button>
          {moreTabsOpen && (
            <div className="res-lib-more-menu">
              {[
                { key: "answers", label: "答题记录" },
                { key: "bilibili", label: "B站视频" },
                { key: "workflows", label: "生成记录" },
                { key: "trash", label: `回收站${trashItems.length > 0 ? ` (${trashItems.length})` : ""}` },
                { key: "audit", label: "操作日志" },
              ].map((t) => (
                <button
                  key={t.key}
                  type="button"
                  className="res-lib-more-item"
                  onClick={() => { setTab(t.key as Tab); setMoreTabsOpen(false); }}
                >
                  {t.label}
                </button>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Resource workbench toolbar */}
      {tab === "resources" && (
        <div className="res-lib-toolbar">
          <div className="res-lib-chip-row">
            <button type="button" className="res-lib-chip" style={filterFolder === "" ? { color: "#2563eb", fontWeight: 600 } : undefined} onClick={() => setFilterFolder("")}>全部</button>
            <button type="button" className="res-lib-chip" style={filterFolder === "__none__" ? { color: "#2563eb", fontWeight: 600 } : undefined} onClick={() => setFilterFolder("__none__")}>未分组</button>
            {folders.map((f) => (
              <button
                key={f.name}
                type="button"
                className="res-lib-chip"
                style={filterFolder === f.name ? { color: "#2563eb", fontWeight: 600 } : undefined}
                onClick={() => setFilterFolder(f.name)}
              >
                📁 {f.name} <span style={{ opacity: 0.6 }}>{f.count}</span>
              </button>
            ))}
            {filterFolder && filterFolder !== "__none__" && (
              <>
                <button className="res-lib-chip" style={{ color: "#2563eb" }} onClick={() => void handleRenameFolder()} type="button">重命名</button>
                <button className="res-lib-chip" style={{ color: "#ef4444" }} onClick={() => void handleDeleteFolder()} type="button">删除目录</button>
              </>
            )}
          </div>
          <div className="res-lib-toolbar-actions">
            <button
              type="button"
              className="res-lib-action-btn primary"
              onClick={() => setShowCreate((v) => !v)}
            >
              {showCreate ? "收起新建" : "+ 新建"}
            </button>
            <button
              type="button"
              className={`res-lib-action-btn ${showAssistant ? "active" : ""}`}
              onClick={() => setShowAssistant((v) => !v)}
            >
              🤖 AI 助手
            </button>
          </div>
        </div>
      )}

      {/* Slim continuation line */}
      {tab === "resources" && (todaySummary || lastOpened) && (
        <div className="res-lib-continue-line">
          <span>📌 今日</span>
          {todaySummary && (
            <button
              type="button"
              className="res-lib-chip"
              style={{ color: todaySummary.due_now > 0 ? "#d97706" : "#059669" }}
              onClick={() => navigate("/practice?tab=review")}
            >
              待复习 {todaySummary.due_now} · 新卡片 {todaySummary.new_available}
            </button>
          )}
          {lastOpened && (
            <>
              <span style={{ opacity: 0.6 }}>|</span>
              <span>上次：{lastOpened.title}</span>
              <button type="button" className="res-lib-chip" style={{ color: "#2563eb" }} onClick={() => void handleResourceClick(lastOpened.id)}>打开</button>
              <button type="button" className="res-lib-chip" style={{ color: "#2563eb" }} onClick={() => void startEditContent(lastOpened.id)}>继续编辑</button>
            </>
          )}
        </div>
      )}

      {/* Filters */}
      {tab !== "bilibili" && tab !== "workflows" && tab !== "wrong" && tab !== "trash" && tab !== "audit" && (
        <div style={{ marginBottom: 12 }}>
          <div className="res-lib-filters" style={{ marginBottom: tab === "resources" && showMoreFilters ? 8 : 0 }}>
            <input
              className="res-lib-search"
              style={{ flex: 1, minWidth: 200 }}
              placeholder={tab === "resources" ? "搜索资源（标题 / 知识点 / 正文 / 标签）..." : "搜索知识点..."}
              value={keyword}
              onChange={(e) => setKeyword(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && (tab === "resources" ? loadResources() : loadQuestions())}
            />
            {tab === "resources" ? (
              <>
                <select className="res-lib-select" value={sortBy} onChange={(e) => setSortBy(e.target.value)}>
                  <option value="created_at_desc">最新优先</option>
                  <option value="pinned_desc">置顶优先</option>
                  <option value="recent_desc">最近访问</option>
                  <option value="quality_desc">质量最高</option>
                  <option value="created_at_asc">最早优先</option>
                  <option value="title_asc">标题 A-Z</option>
                </select>
                <button
                  type="button"
                  className={`res-lib-action-btn ${showMoreFilters ? "active" : ""}`}
                  onClick={() => setShowMoreFilters((v) => !v)}
                >
                  筛选{[filterType, filterStatus, filterDifficulty, filterSource, filterFavorite, tagFilter, subjectFilter].filter(Boolean).length > 0 ? ` (${[filterType, filterStatus, filterDifficulty, filterSource, filterFavorite, tagFilter, subjectFilter].filter(Boolean).length})` : ""} ▾
                </button>
                <button type="button" className="res-lib-action-btn" onClick={() => loadResources(1)}>搜索</button>
              </>
            ) : (
              <>
                <select className="res-lib-select" value={filterType} onChange={(e) => setFilterType(e.target.value)}>
                  <option value="">全部题型</option>
                  {Object.entries(QTYPE_LABELS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                </select>
                <button type="button" className="res-lib-action-btn" onClick={() => loadQuestions()}>搜索</button>
              </>
            )}
          </div>
          {tab === "resources" && showMoreFilters && (
            <div className="res-lib-filters" style={{ marginBottom: 0 }}>
              <select className="res-lib-select" value={filterType} onChange={(e) => setFilterType(e.target.value)}>
                <option value="">全部类型</option>
                {Object.entries(TYPE_LABELS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </select>
              <select className="res-lib-select" value={filterStatus} onChange={(e) => setFilterStatus(e.target.value)}>
                <option value="">全部状态</option>
                {Object.entries(STATUS_LABELS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </select>
              <select className="res-lib-select" value={filterDifficulty} onChange={(e) => setFilterDifficulty(e.target.value)}>
                <option value="">全部难度</option>
                {Object.entries(DIFFICULTY_LABELS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </select>
              <select className="res-lib-select" value={filterSource} onChange={(e) => setFilterSource(e.target.value)}>
                <option value="">全部来源</option>
                <option value="generated">系统生成</option>
                <option value="upload">导入</option>
              </select>
              <select className="res-lib-select" value={filterFavorite} onChange={(e) => setFilterFavorite(e.target.value)}>
                <option value="">全部资源</option>
                <option value="true">仅收藏</option>
              </select>
              <select className="res-lib-select" value={tagFilter} onChange={(e) => setTagFilter(e.target.value)}>
                <option value="">全部标签</option>
                {Object.keys(resources.stats?.by_tag ?? {}).map((t) => (
                  <option key={t} value={t}>{t}</option>
                ))}
              </select>
              <input
                className="res-lib-search"
                placeholder="按学科/知识点筛选 (回车)"
                value={subjectInput}
                onChange={(e) => setSubjectInput(e.target.value)}
                onKeyDown={(e) => { if (e.key === "Enter") setSubjectFilter(subjectInput.trim()); }}
                onBlur={() => setSubjectFilter(subjectInput.trim())}
              />
              <button
                type="button"
                className="res-lib-action-btn"
                onClick={() => { setFilterType(""); setFilterStatus(""); setFilterDifficulty(""); setFilterSource(""); setFilterFavorite(""); setTagFilter(""); setSubjectInput(""); setSubjectFilter(""); setKeyword(""); }}
              >
                清除筛选
              </button>
            </div>
          )}
        </div>
      )}

      {/* Resource library stats */}
      {tab === "resources" && resources.stats && (
        <div className="res-lib-card-meta" style={{ marginBottom: 10 }}>
          共 {resources.stats.total} 个资源
          {Object.entries(resources.stats.by_status).map(([s, n]) => ` · ${STATUS_LABELS[s] || s} ${n}`)}
          {" · "}
          {Object.entries(resources.stats.by_type).map(([t, n]) => `${TYPE_LABELS[t] || t} ${n}`).join(" / ")}
          {resources.stats.by_source && Object.keys(resources.stats.by_source).length > 0 && (
            <>
              {" · "}
              {Object.entries(resources.stats.by_source).map(([s, n]) => `${SOURCE_LABELS[s] || s} ${n}`).join(" / ")}
            </>
          )}
          {workflowFilter && (
            <button
              className="res-lib-delete"
              style={{ marginLeft: 12, color: "#2563eb" }}
              onClick={() => setWorkflowFilter("")}
              type="button"
            >
              清除批次筛选 ({workflowFilter.slice(0, 8)}…)
            </button>
          )}
        </div>
      )}

      {/* Batch actions toolbar */}
      {tab === "resources" && selectedIds.length > 0 && (
        <div className="res-lib-filters" style={{ marginBottom: 10 }}>
          <span className="res-lib-card-meta">已选 {selectedIds.length} 项</span>
          <button className="res-lib-delete" style={{ color: "#16a34a" }} onClick={() => handleBatch("publish")} type="button">批量发布</button>
          <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => handleBatch("archive")} type="button">批量归档</button>
          <button className="res-lib-delete" onClick={() => handleBatch("delete")} type="button">批量删除</button>
          <input
            className="res-lib-search"
            style={{ maxWidth: 130 }}
            placeholder="批量添加标签"
            value={batchTag}
            onChange={(e) => setBatchTag(e.target.value)}
          />
          <button className="res-lib-delete" style={{ color: "#2563eb" }} onClick={() => handleBatch("add_tag", batchTag)} disabled={!batchTag.trim()} type="button">批量加标签</button>
          <input
            className="res-lib-search"
            style={{ maxWidth: 130 }}
            placeholder="移动到目录（留空=移出）"
            value={batchFolder}
            onChange={(e) => setBatchFolder(e.target.value)}
          />
          <button className="res-lib-delete" style={{ color: "#2563eb" }} onClick={() => handleBatch("move_folder", undefined, batchFolder)} type="button">移动到目录</button>
          <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => handleBatchExport()} type="button">批量导出ZIP</button>
          <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => setSelectedIds([])} type="button">取消选择</button>
        </div>
      )}

      {error && <div className="res-lib-error">{error}</div>}
      {notice && (
        <div className="res-lib-card-meta" style={{ marginBottom: 10, color: "#16a34a" }}>
          {notice}
          {lastBatch && (
            <button
              className="res-lib-delete"
              style={{ marginLeft: 10, color: "#d97706" }}
              onClick={() => void handleUndoBatch()}
              type="button"
            >
              撤销上次批量操作
            </button>
          )}
        </div>
      )}
      {lastBatch && !notice && (
        <div className="res-lib-card-meta" style={{ marginBottom: 10 }}>
          <button
            className="res-lib-delete"
            style={{ color: "#d97706" }}
            onClick={() => void handleUndoBatch()}
            type="button"
          >
            撤销上次批量操作
          </button>
        </div>
      )}
      {loading && <div className="res-lib-loading"><Spinner /></div>}

      {/* Library assistant (agent) */}
      {tab === "resources" && showAssistant && (
        <LibraryAssistantPanel
          selectedIds={selectedIds}
          onOpenResource={(id) => void handleResourceClick(id)}
          onApplied={() => loadResources(resources.page)}
        />
      )}

      {/* Unified creation panel */}
      {tab === "resources" && showCreate && (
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
                onClick={() => setCreateTab(t.key)}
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
                    accept=".md,.markdown,.txt,.json,.py,.js,.ts,.java,.c,.cpp,.html,.htm,.css,.csv,.pdf,.docx,.pptx,.xlsx,.png,.jpg,.jpeg"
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
                    accept=".md,.markdown,.txt,.json,.py,.js,.ts,.java,.c,.cpp,.html,.htm,.css,.csv,.pdf,.docx,.pptx,.xlsx,.png,.jpg,.jpeg"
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
      )}

      {/* Resource list */}
      {tab === "resources" && !loading && (
        <div className="res-lib-list">
          {resources.resources.length === 0 ? (
            <p className="res-lib-empty">暂无资源</p>
          ) : (
            resources.resources.map((r) => (
              <div key={r.resource_id} className="res-lib-card res-lib-card-clickable" onClick={() => handleResourceClick(r.resource_id)} role="button" tabIndex={0} onKeyDown={(e) => e.key === "Enter" && handleResourceClick(r.resource_id)}>
                <div className="res-lib-card-top">
                  <span className="res-lib-type">{TYPE_LABELS[r.resource_type] || r.resource_type}</span>
                  <span className="res-lib-kp">{r.knowledge_point}</span>
                  {r.pinned && <span title="已置顶" style={{ fontSize: 12 }}>📌</span>}
                  {r.favorite && <span title="已收藏" style={{ fontSize: 12 }}>⭐</span>}
                  {r.folder ? (
                    <span style={{ fontSize: 12, padding: "1px 8px", borderRadius: 10, background: "var(--bg-card)", color: "#2563eb" }}>📁 {r.folder}</span>
                  ) : null}
                  <span
                    style={{ marginLeft: "auto", fontSize: 12, padding: "1px 8px", borderRadius: 10, background: "var(--bg-card)", color: "#9ca3af" }}
                    title={r.source_origin ? `来源：${r.source_origin}` : undefined}
                  >
                    {SOURCE_LABELS[r.source_type || "generated"] || r.source_type}
                  </span>
                  <span style={{ fontSize: 12, padding: "1px 8px", borderRadius: 10, background: "var(--bg-card)", color: "#9ca3af" }}>
                    {STATUS_LABELS[r.status] || r.status}
                  </span>
                </div>
                <div className="res-lib-card-title">{highlightText(r.title, keyword)}</div>
                <div className="res-lib-card-meta">
                  {DIFFICULTY_LABELS[r.difficulty] || r.difficulty} · 质量 {Math.round(r.quality_score * 100)}%
                  {r.current_version && r.current_version > 1 ? ` · v${r.current_version}` : ""}
                  {r.folder ? ` · 📁 ${r.folder}` : ""}
                  {r.source_origin ? ` · 来源文件 ${r.source_origin}` : ""}
                  {r.workflow_id ? ` · 批次 ${r.workflow_id.slice(0, 8)}` : ""}
                  {r.created_at && ` · ${new Date(r.created_at).toLocaleDateString()}`}
                </div>
                {r.tags && r.tags.length > 0 && (
                  <div className="res-lib-card-meta">{r.tags.map((t) => `#${t}`).join("  ")}</div>
                )}
                <div style={{ display: "flex", gap: 8, marginTop: 8, flexWrap: "wrap", alignItems: "center" }} onClick={(e) => e.stopPropagation()}>
                  <label title="选择" style={{ display: "flex", alignItems: "center", gap: 4, fontSize: 12, color: "#9ca3af", cursor: "pointer" }}>
                    <input type="checkbox" checked={selectedIds.includes(r.resource_id)} onChange={() => toggleSelect(r.resource_id)} />
                  </label>
                  <button className="res-lib-delete" style={{ color: "#2563eb" }} onClick={() => void startEditContent(r.resource_id)} type="button">编辑</button>
                  <button
                    className="res-lib-delete"
                    style={{ color: r.favorite ? "#d97706" : "#9ca3af" }}
                    onClick={() => void handleToggleFavorite(r)}
                    type="button"
                    title="收藏"
                  >
                    {r.favorite ? "★ 已收藏" : "☆ 收藏"}
                  </button>
                  <button
                    className="res-lib-delete"
                    style={{ color: r.pinned ? "#2563eb" : "#9ca3af" }}
                    onClick={() => void handleTogglePinned(r)}
                    type="button"
                  >
                    {r.pinned ? "取消置顶" : "置顶"}
                  </button>
                  <button
                    className="res-lib-delete"
                    style={{ color: "#6b7280" }}
                    onClick={() => setOpenMenuId(openMenuId === r.resource_id ? null : r.resource_id)}
                    type="button"
                  >
                    更多 ▾
                  </button>
                  {openMenuId === r.resource_id && (
                    <div className="res-lib-card-more">
                      {(STATUS_ACTIONS[r.status] || []).map((act) => (
                        <button
                          key={act.target}
                          className="res-lib-delete"
                          style={{ color: act.color || "#9ca3af" }}
                          onClick={() => handleStatusChange(r.resource_id, act.target)}
                          type="button"
                        >
                          {act.label}
                        </button>
                      ))}
                      {r.workflow_id && (
                        <button className="res-lib-delete" style={{ color: "#2563eb" }} onClick={() => setWorkflowFilter(r.workflow_id || "")} type="button">同批次</button>
                      )}
                      <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => setTagEdit({ id: r.resource_id, value: (r.tags || []).join(",") })} type="button">标签</button>
                      <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => handleShowVersions(r.resource_id)} type="button">版本</button>
                      <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => handleRegenerate(r.resource_id)} type="button">重新生成</button>
                      <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => handleExport(r.resource_id, "md")} type="button">导出 MD</button>
                      <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => handleExport(r.resource_id, "docx")} type="button">导出 Word</button>
                      <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => handleExport(r.resource_id, "json")} type="button">导出 JSON</button>
                      <button className="res-lib-delete" onClick={() => handleDeleteResource(r.resource_id)} type="button">删除</button>
                    </div>
                  )}
                </div>
              </div>
            ))
          )}
          {resources.total > 15 && (
            <div className="res-lib-pagination">
              <button disabled={resources.page <= 1} onClick={() => loadResources(resources.page - 1)}>上一页</button>
              <span>{resources.page} / {Math.ceil(resources.total / 15)}</span>
              <button disabled={resources.page * 15 >= resources.total} onClick={() => loadResources(resources.page + 1)}>下一页</button>
            </div>
          )}
        </div>
      )}

      {/* Question bank: AI generate bar */}
      {tab === "questions" && (
        <div className="res-lib-upload" style={{ marginBottom: 10 }}>
          <input
            className="res-lib-upload-title"
            placeholder="输入知识点，AI 生成题目（如：快速排序）"
            value={qGenKp}
            onChange={(e) => setQGenKp(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") void handleGenerateQuestions(); }}
          />
          <input
            className="res-lib-upload-title"
            style={{ maxWidth: 130 }}
            placeholder="学科"
            value={qGenSubject}
            onChange={(e) => setQGenSubject(e.target.value)}
          />
          <select className="res-lib-select" value={qGenLevel} onChange={(e) => setQGenLevel(e.target.value)}>
            <option value="beginner">入门</option>
            <option value="intermediate">中等</option>
            <option value="advanced">进阶</option>
          </select>
          <button
            className="res-lib-upload-submit"
            onClick={() => void handleGenerateQuestions()}
            disabled={!qGenKp.trim() || qGenLoading}
            type="button"
          >
            {qGenLoading ? "生成中..." : "AI 生成题目"}
          </button>
        </div>
      )}

      {/* Question bank */}
      {tab === "questions" && !loading && (
        <div className="res-lib-list">
          {questions.questions.length === 0 ? (
            <p className="res-lib-empty">暂无题目</p>
          ) : (
            questions.questions.map((q) => (
              <div key={q.id} className="res-lib-card">
                <div className="res-lib-card-top">
                  <span className="res-lib-type">{QTYPE_LABELS[q.question_type] || q.question_type}</span>
                  <span className="res-lib-kp">{q.knowledge_point}</span>
                </div>
                <div className="res-lib-card-title">{q.stem.length > 100 ? q.stem.slice(0, 100) + "..." : q.stem}</div>
                <div className="res-lib-card-meta">
                  {q.difficulty_level} · {q.subject}
                  {q.tags.length > 0 && ` · ${q.tags.join(", ")}`}
                </div>
                <div style={{ display: "flex", gap: 6, marginTop: 8 }}>
                  <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => setExpandedQuestionId(expandedQuestionId === q.id ? null : q.id)} type="button">
                    {expandedQuestionId === q.id ? "收起" : "查看答案/解析"}
                  </button>
                  <button
                    className="res-lib-delete"
                    style={{ color: "#9ca3af" }}
                    onClick={() => setEditQ({ id: q.id, stem: q.stem, answer: typeof q.answer === "string" ? q.answer : JSON.stringify(q.answer ?? ""), explanation: q.explanation || "" })}
                    type="button"
                  >
                    编辑
                  </button>
                  <button className="res-lib-delete" onClick={() => handleDeleteQuestion(q.id)} type="button">删除</button>
                </div>
                {editQ && editQ.id === q.id && (
                  <div style={{ marginTop: 8 }}>
                    <textarea value={editQ.stem} onChange={(e) => setEditQ({ ...editQ, stem: e.target.value })} rows={2} style={{ width: "100%", marginBottom: 4 }} placeholder="题干" />
                    <input value={editQ.answer} onChange={(e) => setEditQ({ ...editQ, answer: e.target.value })} placeholder="答案" style={{ width: "100%", marginBottom: 4 }} />
                    <textarea value={editQ.explanation} onChange={(e) => setEditQ({ ...editQ, explanation: e.target.value })} rows={2} style={{ width: "100%", marginBottom: 4 }} placeholder="解析" />
                    <button className="res-lib-delete" style={{ color: "#16a34a" }} onClick={() => void handleSaveQuestionEdit()} type="button">保存修改</button>
                    <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => setEditQ(null)} type="button">取消</button>
                  </div>
                )}
                {expandedQuestionId === q.id && (
                  <div style={{ marginTop: 8, fontSize: 13, color: "var(--text-tertiary)", lineHeight: 1.6 }}>
                    {Array.isArray(q.options) && q.options.length > 0 && (
                      <div>
                        {q.options.map((opt: unknown, i: number) => (
                          <div key={i}>{String(opt)}</div>
                        ))}
                      </div>
                    )}
                    {!Array.isArray(q.options) && q.options != null && <div>选项：{String(q.options)}</div>}
                    <div style={{ marginTop: 4 }}><strong>答案：</strong>{typeof q.answer === "string" ? q.answer : JSON.stringify(q.answer)}</div>
                    {q.explanation && <div><strong>解析：</strong>{q.explanation}</div>}
                  </div>
                )}
              </div>
            ))
          )}
        </div>
      )}

      {/* Answer history */}
      {tab === "answers" && !loading && (
        <div className="res-lib-list">
          {answers.length === 0 ? (
            <p className="res-lib-empty">暂无答题记录</p>
          ) : (
            answers.map((a) => (
              <div key={a.id} className="res-lib-card">
                <div className="res-lib-card-top">
                  <span className={`res-lib-type ${a.is_correct ? "res-lib-correct" : "res-lib-wrong"}`}>
                    {a.is_correct ? "✓ 正确" : "✗ 错误"}
                  </span>
                  {a.score != null && <span className="res-lib-kp">{a.score}分</span>}
                </div>
                <div className="res-lib-card-title">
                  答案：{typeof a.user_answer === "string" ? a.user_answer : JSON.stringify(a.user_answer)}
                </div>
                <div className="res-lib-card-meta">
                  题目 ID: {a.question_id?.slice(0, 8)}...
                  {a.grading_method === "llm" ? " · AI 评分" : ""}
                  {a.time_spent_seconds ? ` · 用时 ${a.time_spent_seconds}秒` : ""}
                  {a.submitted_at && ` · ${new Date(a.submitted_at).toLocaleString()}`}
                </div>
              </div>
            ))
          )}
        </div>
      )}

      {/* Generation records (workflows) */}
      {tab === "workflows" && !loading && (
        <div className="res-lib-list">
          {workflows.length === 0 ? (
            <p className="res-lib-empty">暂无生成记录</p>
          ) : (
            workflows.map((w) => (
              <div key={w.workflow_id} className={`res-lib-card ${w.status === "failed" ? "res-lib-card-failed" : ""}`}>
                <div className="res-lib-card-top">
                  <span className={`res-lib-type ${w.status === "failed" ? "res-lib-wrong" : w.status === "success" ? "res-lib-correct" : ""}`}>{w.status}</span>
                  <span className="res-lib-kp">{w.knowledge_point || w.subject || "—"}</span>
                  <span style={{ marginLeft: "auto", fontSize: 12, color: "#9ca3af" }}>{w.task_count} 个任务</span>
                </div>
                <div className="res-lib-card-title">工作流 {w.workflow_id.slice(0, 8)}…</div>
                <div className="res-lib-card-meta">
                  {w.subject ? `学科: ${w.subject}` : ""}
                  {w.difficulty ? ` · 难度: ${w.difficulty}` : ""}
                  {w.current_agent ? ` · Agent: ${w.current_agent}` : ""}
                  {w.created_at ? ` · ${new Date(w.created_at).toLocaleString()}` : ""}
                </div>
                {w.error && (
                  <div className="res-lib-error" style={{ marginTop: 6 }}>失败原因：{w.error}</div>
                )}
                <div style={{ display: "flex", gap: 6, marginTop: 8 }} onClick={(e) => e.stopPropagation()}>
                  <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => showWorkflowCheckpoints(w.workflow_id)} type="button">查看快照</button>
                  {w.knowledge_point && (
                    <button
                      className="res-lib-delete"
                      style={{ color: "#2563eb" }}
                      onClick={() => void handleRerunWorkflow(w.workflow_id)}
                      disabled={rerunLoadingId === w.workflow_id}
                      type="button"
                    >
                      {rerunLoadingId === w.workflow_id ? "提交中..." : w.status === "failed" ? "重试生成" : "再次生成"}
                    </button>
                  )}
                </div>
              </div>
            ))
          )}
        </div>
      )}

      {/* Wrong-question book */}
      {tab === "wrong" && !loading && (
        <div className="res-lib-list">
          {wrongQuestions.length === 0 ? (
            <p className="res-lib-empty">暂无错题，继续保持！</p>
          ) : (
            wrongQuestions.map((q) => (
              <div key={q.question_id} className="res-lib-card">
                <div className="res-lib-card-top">
                  <span className="res-lib-type">{QTYPE_LABELS[q.question_type] || q.question_type}</span>
                  <span className="res-lib-kp">{q.knowledge_point}</span>
                  <span style={{ marginLeft: "auto", fontSize: 12, color: "#ef4444" }}>错 {q.wrong_count} 次</span>
                </div>
                <div className="res-lib-card-title">{q.stem}</div>
                <div className="res-lib-card-meta">
                  {q.difficulty_level} · {q.subject}
                  {q.last_submitted ? ` · 最近 ${new Date(q.last_submitted).toLocaleString()}` : ""}
                </div>
                <div style={{ display: "flex", gap: 6, marginTop: 8 }}>
                  <button
                    className="res-lib-delete"
                    style={{ color: "#9ca3af" }}
                    onClick={() => setExpandedQuestionId(expandedQuestionId === q.question_id ? null : q.question_id)}
                    type="button"
                  >
                    {expandedQuestionId === q.question_id ? "收起" : "查看答案/解析"}
                  </button>
                  <button
                    className="res-lib-delete"
                    style={{ color: "#16a34a" }}
                    onClick={() => navigate(`/practice?knowledge_point=${encodeURIComponent(q.knowledge_point || "")}&auto=1`)}
                    type="button"
                  >
                    去重练
                  </button>
                </div>
                {expandedQuestionId === q.question_id && (
                  <div style={{ marginTop: 8, fontSize: 13, color: "var(--text-tertiary)", lineHeight: 1.6 }}>
                    {Array.isArray(q.options) && q.options.length > 0 && (
                      <div>
                        {q.options.map((opt: unknown, i: number) => (
                          <div key={i}>{String(opt)}</div>
                        ))}
                      </div>
                    )}
                    {!Array.isArray(q.options) && q.options != null && <div>选项：{String(q.options)}</div>}
                    <div style={{ marginTop: 4 }}><strong>答案：</strong>{typeof q.answer === "string" ? q.answer : JSON.stringify(q.answer)}</div>
                    {q.explanation && <div><strong>解析：</strong>{q.explanation}</div>}
                  </div>
                )}
              </div>
            ))
          )}
        </div>
      )}

      {/* Recycle bin */}
      {tab === "trash" && (
        <div className="res-lib-list">
          {trashLoading ? (
            <div className="res-lib-loading"><Spinner /></div>
          ) : trashItems.length === 0 ? (
            <p className="res-lib-empty">回收站为空</p>
          ) : (
            trashItems.map((r) => (
              <div key={r.resource_id} className="res-lib-card">
                <div className="res-lib-card-top">
                  <span className="res-lib-type">{TYPE_LABELS[r.resource_type] || r.resource_type}</span>
                  <span className="res-lib-kp">{r.knowledge_point}</span>
                  <span style={{ marginLeft: "auto", fontSize: 12, color: "#9ca3af" }}>
                    {SOURCE_LABELS[r.source_type || "generated"] || r.source_type}
                  </span>
                </div>
                <div className="res-lib-card-title">{r.title}</div>
                <div className="res-lib-card-meta">
                  {DIFFICULTY_LABELS[r.difficulty] || r.difficulty}
                  {r.deleted_at ? ` · 删除于 ${new Date(r.deleted_at).toLocaleString()}` : ""}
                  {r.created_at ? ` · 创建于 ${new Date(r.created_at).toLocaleDateString()}` : ""}
                </div>
                <div style={{ display: "flex", gap: 6, marginTop: 8 }}>
                  <button
                    className="res-lib-delete"
                    style={{ color: "#16a34a" }}
                    onClick={() => void handleRestoreResource(r.resource_id)}
                    type="button"
                  >
                    恢复
                  </button>
                  <button
                    className="res-lib-delete"
                    onClick={() => void handlePermanentDelete(r.resource_id, r.title)}
                    type="button"
                  >
                    永久删除
                  </button>
                </div>
              </div>
            ))
          )}
        </div>
      )}

      {/* Audit logs */}
      {tab === "audit" && (
        <div className="res-lib-list">
          {auditLogs.length === 0 ? (
            <p className="res-lib-empty">暂无操作日志</p>
          ) : (
            auditLogs.map((log, idx) => (
              <div key={idx} className="res-lib-card">
                <div className="res-lib-card-top">
                  <span className="res-lib-type">{log.action}</span>
                  <span className="res-lib-kp">{log.created_at ? new Date(log.created_at).toLocaleString() : ""}</span>
                </div>
                <div className="res-lib-card-meta" style={{ marginTop: 4, wordBreak: "break-all" }}>
                  {JSON.stringify(log.detail)}
                </div>
              </div>
            ))
          )}
        </div>
      )}

      {/* Bilibili search */}
      {tab === "bilibili" && (
        <div className="res-lib-bili">
          <div className="res-lib-bili-search">
            <input
              className="res-lib-search"
              placeholder="搜索B站教学视频..."
              value={biliKeyword}
              onChange={(e) => setBiliKeyword(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && handleBiliSearch()}
            />
            <button className="res-lib-bili-btn" onClick={handleBiliSearch} disabled={loading}>搜索</button>
          </div>
          {biliResults && (
            <div className="res-lib-list">
              {biliResults.results.length === 0 ? (
                <p className="res-lib-empty">未找到结果</p>
              ) : (
                biliResults.results.map((v) => (
                  <a key={v.bvid} className="res-lib-card res-lib-bili-card" href={v.url} target="_blank" rel="noopener noreferrer">
                    {v.pic && <img className="res-lib-bili-pic" src={v.pic} alt="" loading="lazy" />}
                    <div>
                      <div className="res-lib-card-title">{v.title}</div>
                      <div className="res-lib-card-meta">{v.author} · {v.duration} · {v.play.toLocaleString()} 播放</div>
                    </div>
                  </a>
                ))
              )}
            </div>
          )}
        </div>
      )}

      {/* Resource detail overlay */}
      {selectedResource && (
        <div className="res-lib-detail-overlay" onClick={() => setSelectedResource(null)} role="button" tabIndex={0} onKeyDown={(e) => e.key === "Escape" && setSelectedResource(null)}>
          <div className="res-lib-detail" onClick={(e) => e.stopPropagation()}>
            <div className="res-lib-detail-header">
              <div>
                <span className="res-lib-type">{TYPE_LABELS[selectedResource.resource_type] || selectedResource.resource_type}</span>
                <strong>{selectedResource.title}</strong>
              </div>
              <button className="res-lib-detail-close" onClick={() => setSelectedResource(null)} type="button">✕</button>
            </div>
            <div className="res-lib-detail-body">
              <details className="res-lib-manage-details">
                <summary>⚙ 管理操作（质量分 / 目录 / 派生 / 分享 / 统计）</summary>
              <div className="res-lib-card-meta" style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8, flexWrap: "wrap" }}>
                <span>质量分：{Math.round((selectedResource.quality_score ?? 0) * 100)}%</span>
                <input
                  type="number"
                  min={0}
                  max={100}
                  value={detailQuality}
                  onChange={(e) => setDetailQuality(e.target.value)}
                  style={{ width: 70 }}
                />
                <button className="res-lib-delete" style={{ color: "#2563eb" }} onClick={() => void handleSaveQuality()} type="button">保存质量分</button>
                <button className="res-lib-delete" style={{ color: "#2563eb" }} onClick={() => void handleDetailSummary()} disabled={detailAiLoading} type="button">
                  {detailAiLoading ? "总结中..." : "AI 总结"}
                </button>
                {selectedResource.metadata?.source_type ? (
                  <span>· 来源：{SOURCE_LABELS[String(selectedResource.metadata.source_type)] || String(selectedResource.metadata.source_type)}</span>
                ) : null}
                {selectedResource.metadata?.workflow_id ? (
                  <span>· 批次：{String(selectedResource.metadata.workflow_id).slice(0, 8)}…</span>
                ) : null}
              </div>
              <div className="res-lib-card-meta" style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8, flexWrap: "wrap" }}>
                <span>目录：</span>
                <input
                  value={detailFolder}
                  onChange={(e) => setDetailFolder(e.target.value)}
                  placeholder="未分组（输入目录名）"
                  style={{ width: 160 }}
                />
                <button className="res-lib-delete" style={{ color: "#2563eb" }} onClick={() => void handleSaveFolder()} type="button">保存目录</button>
              </div>
              <div className="res-lib-card-meta" style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8, flexWrap: "wrap" }}>
                <span>由此资源派生：</span>
                {(["quiz", "mindmap", "document"] as const).map((t) => (
                  <button
                    key={t}
                    className="res-lib-delete"
                    style={{ color: "#2563eb" }}
                    onClick={() => void handleDerive(t)}
                    disabled={!!deriveLoading}
                    type="button"
                  >
                    {deriveLoading === t ? "生成中..." : TYPE_LABELS[t]}
                  </button>
                ))}
                <select className="res-lib-select" value={shareExpiresDays} onChange={(e) => setShareExpiresDays(e.target.value)}>
                  <option value="7">分享 7 天</option>
                  <option value="30">分享 30 天</option>
                  <option value="0">永久分享</option>
                </select>
                <button className="res-lib-delete" style={{ color: "#2563eb" }} onClick={() => void handleShare()} type="button">生成分享链接</button>
                {shareLink && (
                  <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => void handleUnshare()} type="button">取消分享</button>
                )}
              </div>
              {shareLink && (
                <div className="res-lib-card-meta" style={{ marginBottom: 8, display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
                  <span>只读链接：</span>
                  <input readOnly value={shareLink} style={{ flex: 1, minWidth: 200 }} onFocus={(e) => e.currentTarget.select()} />
                  <button
                    className="res-lib-delete"
                    style={{ color: "#2563eb" }}
                    onClick={() => { void navigator.clipboard?.writeText(shareLink).then(() => setNotice("已复制分享链接")).catch(() => {}); }}
                    type="button"
                  >
                    复制
                  </button>
                </div>
              )}
              {resourceUsage && (
                <div className="res-lib-card-meta" style={{ marginBottom: 8 }}>
                  使用统计：浏览 {resourceUsage.usage.view || 0} · 导出 {resourceUsage.usage.export || 0}
                  {" · "}派生 {resourceUsage.usage.derived || 0} · 被派生 {resourceUsage.usage.derived_from || 0}
                  {" · "}分享浏览 {resourceUsage.usage.share_view || 0}
                  {" · "}关联学习记录 {resourceUsage.learning_records.count}
                  {resourceUsage.learning_records.avg_score != null ? `（均分 ${resourceUsage.learning_records.avg_score}）` : ""}
                  {" · "}题库题目 {resourceUsage.question_count}
                </div>
              )}
              </details>
              {Array.isArray(selectedResource.metadata?.rag_titles) && (selectedResource.metadata?.rag_titles as string[]).length > 0 && (
                <div className="res-lib-card-meta" style={{ marginBottom: 8 }}>
                  参考来源：{(selectedResource.metadata?.rag_titles as string[]).join(" / ")}
                </div>
              )}
              {detailAiReply && (
                <div className="res-lib-card" style={{ marginBottom: 10 }}>
                  <div className="res-lib-card-top">
                    <span className="res-lib-type" style={{ background: "#eef2ff", color: "#2563eb" }}>🤖 助手总结</span>
                  </div>
                  <div className="res-lib-card-meta" style={{ marginTop: 6, whiteSpace: "pre-wrap", lineHeight: 1.6 }}>{detailAiReply}</div>
                </div>
              )}
              <ResourceRenderer resource={selectedResource} />
            </div>
          </div>
        </div>
      )}
      {detailLoading && <div className="res-lib-loading"><Spinner /></div>}

      {/* Version history overlay */}
      {versions && (
        <div className="res-lib-detail-overlay" onClick={() => setVersions(null)} role="button" tabIndex={0} onKeyDown={(e) => e.key === "Escape" && setVersions(null)}>
          <div className="res-lib-detail" onClick={(e) => e.stopPropagation()}>
            <div className="res-lib-detail-header">
              <div>
                <strong>版本历史 · {versions.title}</strong>
              </div>
              <button className="res-lib-detail-close" onClick={() => setVersions(null)} type="button">✕</button>
            </div>
            <div className="res-lib-detail-body">
              {versions.versions.length >= 2 && (
                <button
                  className="res-lib-delete"
                  style={{ color: "#9ca3af", marginBottom: 8 }}
                  onClick={() => handleDiffVersions(versions.resource_id || "", versions.versions[1].version_no, versions.versions[0].version_no)}
                  type="button"
                >
                  对比最新两版（v{versions.versions[1].version_no} → v{versions.versions[0].version_no}）
                </button>
              )}
              {versionDiff && (
                <pre style={{ whiteSpace: "pre-wrap", fontSize: 12, maxHeight: 220, overflow: "auto", background: "var(--bg-card)", padding: 8, borderRadius: 6, marginBottom: 10 }}>{versionDiff}</pre>
              )}
              {versions.versions.length === 0 ? (
                <p className="res-lib-empty">暂无版本记录</p>
              ) : (
                versions.versions.map((v, idx) => (
                  <div key={v.version_no} style={{ border: "1px solid var(--border-primary)", borderRadius: 8, padding: 12, marginBottom: 10 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6 }}>
                      <strong>
                        v{v.version_no}
                        {v.version_no === versions.current_version ? "（当前）" : ""}
                      </strong>
                      <span style={{ fontSize: 12, color: "var(--text-tertiary)" }}>
                        {v.char_count} 字符
                        {v.model_name ? ` · ${v.model_name}` : ""}
                        {v.created_at ? ` · ${new Date(v.created_at).toLocaleString()}` : ""}
                      </span>
                    </div>
                    {versions.versions[idx + 1] && (
                      <button
                        className="res-lib-delete"
                        style={{ color: "#9ca3af", marginBottom: 6 }}
                        onClick={() => handleDiffVersions(versions.resource_id || "", versions.versions[idx + 1].version_no, v.version_no)}
                        type="button"
                      >
                        与 v{versions.versions[idx + 1].version_no} 对比
                      </button>
                    )}
                    {v.version_no !== versions.current_version && (
                      <button
                        className="res-lib-delete"
                        style={{ color: "#d97706", marginBottom: 6, marginLeft: 6 }}
                        onClick={() => void handleRestoreVersion(versions.resource_id || "", v.version_no)}
                        type="button"
                      >
                        回滚到此版本
                      </button>
                    )}
                    <div style={{ whiteSpace: "pre-wrap", fontSize: 13, maxHeight: 240, overflow: "auto", color: "var(--text-tertiary)" }}>
                      {v.content || v.preview}
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}
      {versionsLoading && <div className="res-lib-loading"><Spinner /></div>}

      {/* Workflow checkpoint overlay */}
      {workflowCheckpoints && (
        <div className="res-lib-detail-overlay" onClick={() => setWorkflowCheckpoints(null)} role="button" tabIndex={0} onKeyDown={(e) => e.key === "Escape" && setWorkflowCheckpoints(null)}>
          <div className="res-lib-detail" onClick={(e) => e.stopPropagation()}>
            <div className="res-lib-detail-header">
              <strong>工作流快照 · {workflowCheckpoints.workflow_id.slice(0, 8)}…</strong>
              <button className="res-lib-detail-close" onClick={() => setWorkflowCheckpoints(null)} type="button">✕</button>
            </div>
            <div className="res-lib-detail-body">
              {!workflowCheckpoints.enabled ? (
                <p className="res-lib-empty">当前未启用 Postgres checkpointer（memory 模式），无快照记录。</p>
              ) : workflowCheckpoints.checkpoints.length === 0 ? (
                <p className="res-lib-empty">该工作流暂无快照。</p>
              ) : (
                workflowCheckpoints.checkpoints.map((c, idx) => (
                  <div key={c.checkpoint_id || idx} style={{ border: "1px solid var(--border-primary)", borderRadius: 8, padding: 10, marginBottom: 8 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", fontSize: 13 }}>
                      <strong>step {c.step ?? "-"}</strong>
                      <span style={{ color: "var(--text-tertiary)" }}>{c.intent || "-"} · errors {c.errors ?? 0}</span>
                    </div>
                    {c.next && c.next.length > 0 && (
                      <div style={{ fontSize: 12, color: "var(--text-tertiary)" }}>next: {c.next.join(", ")}</div>
                    )}
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}
      {workflowCpLoading && <div className="res-lib-loading"><Spinner /></div>}

      {/* Content edit overlay (Markdown editor with autosave draft + preview) */}
      {editContent && (
        <div className="res-lib-detail-overlay" onClick={() => setEditContent(null)} role="button" tabIndex={0} onKeyDown={(e) => e.key === "Escape" && setEditContent(null)}>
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
              <button className="res-lib-detail-close" onClick={() => setEditContent(null)} type="button">✕</button>
            </div>
            <div className="res-lib-detail-body">
              <div style={{ display: "flex", gap: 12, alignItems: "flex-start", flexWrap: "wrap" }}>
                <div style={{ flex: "1 1 420px", minWidth: 0 }}>
                  {editPreview ? (
                    <div style={{ border: "1px solid var(--border-primary)", borderRadius: 8, padding: 12, minHeight: 300, maxHeight: "55vh", overflow: "auto" }}>
                      <ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[rehypeSanitize]}>{editContent.value}</ReactMarkdown>
                    </div>
                  ) : (
                    <textarea
                      value={editContent.value}
                      onChange={(e) => handleEditContentChange(e.target.value)}
                      style={{ width: "100%", minHeight: 300, fontSize: 13, fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace" }}
                      placeholder="支持 Markdown 语法..."
                    />
                  )}
                  {editDraftInfo && (
                    <div className="res-lib-card-meta" style={{ marginTop: 6, display: "flex", alignItems: "center", gap: 8 }}>
                      <span>{editDraftInfo}</span>
                      <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={handleDiscardDraft} type="button">放弃草稿</button>
                    </div>
                  )}
                  <div style={{ marginTop: 8, display: "flex", gap: 8 }}>
                    <button className="btn-primary" onClick={() => void handleSaveContent()} disabled={editContentLoading} type="button">
                      {editContentLoading ? "保存中..." : "保存（生成新版本）"}
                    </button>
                    <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => setEditContent(null)} type="button">取消</button>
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
                        {editorAiResult.text || "（无内容）"}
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
                        <button type="button" className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => setEditorAiResult(null)}>忽略</button>
                      </div>
                    </div>
                  )}
                </div>
              </div>
            </div>
          </div>
        </div>
      )}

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
                    <button
                      key={t.id}
                      type="button"
                      onClick={() => handleUseTemplate(t)}
                      style={{ textAlign: "left", border: "1px solid var(--border-primary)", borderRadius: 8, padding: 12, background: "var(--bg-card)", color: "var(--text-primary)", cursor: "pointer" }}
                    >
                      <div style={{ fontWeight: 600, marginBottom: 4 }}>{t.name}</div>
                      <div className="res-lib-card-meta">{t.description}</div>
                    </button>
                  ))}
                </div>
              )}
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

      {/* Tag edit overlay */}
      {tagEdit && (
        <div className="res-lib-detail-overlay" onClick={() => setTagEdit(null)} role="button" tabIndex={0} onKeyDown={(e) => e.key === "Escape" && setTagEdit(null)}>
          <div className="res-lib-detail" style={{ maxWidth: 420 }} onClick={(e) => e.stopPropagation()}>
            <div className="res-lib-detail-header">
              <strong>编辑标签</strong>
              <button className="res-lib-detail-close" onClick={() => setTagEdit(null)} type="button">✕</button>
            </div>
            <div className="res-lib-detail-body">
              <p className="res-lib-card-meta">多个标签用逗号分隔（最多 20 个，每个 ≤32 字符）</p>
              <input
                className="res-lib-search"
                style={{ width: "100%", margin: "8px 0" }}
                value={tagEdit.value}
                onChange={(e) => setTagEdit({ ...tagEdit, value: e.target.value })}
                placeholder="如：重点,排序"
              />
              <button className="btn-primary" onClick={handleSaveTags} type="button">保存</button>
            </div>
          </div>
        </div>
      )}

      {/* Video player overlay */}
      {videoPlayerUrl && (
        <div className="res-lib-detail-overlay" onClick={() => setVideoPlayerUrl(null)} role="button" tabIndex={0} onKeyDown={(e) => e.key === "Escape" && setVideoPlayerUrl(null)}>
          <div className="res-lib-detail" onClick={(e) => e.stopPropagation()}>
            <div className="res-lib-detail-header">
              <strong>视频播放</strong>
              <button className="res-lib-detail-close" onClick={() => setVideoPlayerUrl(null)} type="button">✕</button>
            </div>
            <div className="res-lib-detail-body">
              <video controls autoPlay style={{ width: "100%", maxHeight: 500 }} src={videoPlayerUrl} />
            </div>
          </div>
        </div>
      )}

      {/* Personal Knowledge Base tab */}
      {tab === "knowledge" && (
        <KnowledgeBaseSection />
      )}
    </div>
  );
}


function KnowledgeBaseSection() {
  const [docs, setDocs] = useState<Array<{ title: string; subject: string; source: string; chunk_count: number; tags: string[] }>>([]);
  const [sources, setSources] = useState<Array<{ kind: string; title: string; subject: string | null; chunk_count: number; linked_resource_id: string | null; linked_resource_status: string | null }>>([]);
  const [stats, setStats] = useState<{ total_chunks: number; documents: number }>({ total_chunks: 0, documents: 0 });
  const [uploading, setUploading] = useState(false);
  const [uploadTitle, setUploadTitle] = useState("");
  const [uploadSubject, setUploadSubject] = useState("通用");
  const [loading, setLoading] = useState(true);
  const fileRef = { current: null as HTMLInputElement | null };

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [docsData, statsData, sourcesData] = await Promise.all([
        apiGet<Array<{ title: string; subject: string; source: string; chunk_count: number; tags: string[] }>>("/knowledge/my-documents"),
        apiGet<{ total_chunks: number; documents: number }>("/knowledge/my-stats"),
        apiGet<{ items: Array<{ kind: string; title: string; subject: string | null; chunk_count: number; linked_resource_id: string | null; linked_resource_status: string | null }> }>("/knowledge/sources"),
      ]);
      setDocs(docsData);
      setStats(statsData);
      setSources(sourcesData.items || []);
    } catch { /* ignore */ }
    setLoading(false);
  }, []);

  useEffect(() => { loadData(); }, [loadData]);

  const handleUpload = async () => {
    const files = Array.from(fileRef.current?.files ?? []);
    if (files.length === 0 || !uploadTitle.trim()) return;
    setUploading(true);
    try {
      for (const file of files) {
        const formData = new FormData();
        formData.append("file", file);
        const baseTitle = uploadTitle.trim();
        const title = files.length > 1 ? `${baseTitle}-${file.name}` : baseTitle;
        const params = new URLSearchParams({ title, subject: uploadSubject });
        await fetch(`/api/v1/knowledge/upload?${params}`, {
          method: "POST",
          headers: { Authorization: `Bearer ${localStorage.getItem("autolearning_access_token") || ""}` },
          body: formData,
        });
      }
      setUploadTitle("");
      if (fileRef.current) fileRef.current.value = "";
      await loadData();
    } catch { /* ignore */ }
    setUploading(false);
  };

  const handleDelete = async (title: string) => {
    if (!confirm(`确定删除「${title}」？`)) return;
    try {
      await apiDelete(`/knowledge/my-documents/${encodeURIComponent(title)}`);
      await loadData();
    } catch { /* ignore */ }
  };

  return (
    <div style={{ padding: 16 }}>
      <h3 style={{ margin: "0 0 16px", fontSize: 16 }}>个人知识库</h3>
      <p style={{ fontSize: 13, color: "#9ca3af", marginBottom: 16 }}>
        上传文档到个人知识库，AI 辅导时会优先引用你上传的内容。支持 PDF、DOCX、PPTX、TXT、MD 格式。
      </p>

      {/* Stats */}
      <div style={{ display: "flex", gap: 16, marginBottom: 16 }}>
        <div style={{ padding: 12, background: "var(--bg-card)", borderRadius: 8, flex: 1 }}>
          <div style={{ fontSize: 24, fontWeight: 700 }}>{stats.documents}</div>
          <div style={{ fontSize: 12, color: "var(--text-tertiary)" }}>文档数</div>
        </div>
        <div style={{ padding: 12, background: "var(--bg-card)", borderRadius: 8, flex: 1 }}>
          <div style={{ fontSize: 24, fontWeight: 700 }}>{stats.total_chunks}</div>
          <div style={{ fontSize: 12, color: "var(--text-tertiary)" }}>知识片段</div>
        </div>
      </div>

      {/* Upload form */}
      <div style={{ padding: 16, border: "1px solid var(--border-primary)", borderRadius: 8, marginBottom: 16 }}>
        <div style={{ fontWeight: 600, marginBottom: 8, fontSize: 14 }}>上传文档</div>
        <div style={{ display: "flex", gap: 8, marginBottom: 8 }}>
          <input
            type="text"
            placeholder="文档标题"
            value={uploadTitle}
            onChange={(e) => setUploadTitle(e.target.value)}
            style={{ flex: 1, padding: "6px 10px", borderRadius: 6, border: "1px solid var(--border-primary)", background: "var(--bg-input)", color: "var(--text-primary)", fontSize: 13 }}
          />
          <input
            type="text"
            placeholder="学科（可选）"
            value={uploadSubject}
            onChange={(e) => setUploadSubject(e.target.value)}
            style={{ width: 120, padding: "6px 10px", borderRadius: 6, border: "1px solid var(--border-primary)", background: "var(--bg-input)", color: "var(--text-primary)", fontSize: 13 }}
          />
        </div>
        <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
          <input
            ref={(el) => { fileRef.current = el; }}
            type="file"
            multiple
            accept=".pdf,.docx,.pptx,.txt,.md,.json,.py,.js,.ts"
            style={{ fontSize: 13 }}
          />
          <button
            onClick={handleUpload}
            disabled={uploading || !uploadTitle.trim()}
            style={{ padding: "6px 16px", borderRadius: 6, border: "none", background: uploadTitle.trim() ? "var(--accent-primary)" : "var(--bg-card)", color: "white", cursor: "pointer", fontSize: 13, whiteSpace: "nowrap" }}
          >
            {uploading ? "上传中..." : "上传"}
          </button>
        </div>
      </div>

      {/* Unified sources overview */}
      {sources.length > 0 && (
        <div style={{ marginBottom: 16, padding: 12, border: "1px solid var(--border-primary)", borderRadius: 8 }}>
          <div style={{ fontWeight: 600, fontSize: 14, marginBottom: 8 }}>统一来源总览（个人知识库 + 资源导入）</div>
          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            {sources.map((s, i) => (
              <div key={i} style={{ display: "flex", gap: 8, alignItems: "center", fontSize: 12, color: "var(--text-tertiary)", flexWrap: "wrap" }}>
                <span className="res-lib-type">{s.kind === "kb_document" ? "知识库文档" : "资源导入"}</span>
                <span style={{ color: "var(--text-primary)" }}>{s.title}</span>
                <span>· {s.subject || "通用"} · {s.chunk_count} 个片段</span>
                {s.linked_resource_id && <span>· 关联资源 {s.linked_resource_id.slice(0, 8)}（{STATUS_LABELS[s.linked_resource_status || ""] || s.linked_resource_status}）</span>}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Document list */}
      {loading ? (
        <div style={{ textAlign: "center", padding: 32 }}><Spinner /></div>
      ) : docs.length === 0 ? (
        <div style={{ textAlign: "center", padding: 32, color: "var(--text-tertiary)" }}>
          暂无文档，上传你的学习资料开始使用。
        </div>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          {docs.map((doc, i) => (
            <div key={i} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: "10px 14px", border: "1px solid var(--border-primary)", borderRadius: 8 }}>
              <div>
                <div style={{ fontWeight: 500, fontSize: 14 }}>{doc.title}</div>
                <div style={{ fontSize: 12, color: "var(--text-tertiary)" }}>
                  {doc.subject} · {doc.chunk_count} 个片段
                  {doc.tags?.length > 0 && ` · ${doc.tags.slice(0, 3).join(", ")}`}
                </div>
              </div>
              <button
                onClick={() => handleDelete(doc.title)}
                style={{ padding: "4px 10px", borderRadius: 6, border: "1px solid var(--status-error)", background: "transparent", color: "var(--status-error)", cursor: "pointer", fontSize: 12 }}
              >
                删除
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
