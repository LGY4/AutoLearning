import { useState, useEffect, useCallback } from "react";
import { useNavigate } from "react-router-dom";
import { apiGet, apiDelete, apiPatch, apiPost, apiPostForm } from "../api/client";
import { useAppContext } from "../context/AppContext";
import { useTaskPolling } from "../hooks/useTaskPolling";
import { Spinner } from "../components/common/Spinner";
import { ResourceRenderer } from "../components/resource/ResourceRenderer";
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
  };
}

interface UploadPreview {
  filename: string;
  size: number;
  parse_status: string;
  parse_error: string | null;
  char_count: number;
  content_preview: string;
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

type Tab = "resources" | "questions" | "answers" | "bilibili" | "knowledge" | "workflows" | "wrong" | "trash";

export function ResourceLibraryPage() {
  const { state } = useAppContext();
  const userId = state.user?.id;
  const navigate = useNavigate();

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
  const [editContentLoading, setEditContentLoading] = useState(false);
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

  // Library assistant (agent) state
  const [assistantInput, setAssistantInput] = useState("");
  const [assistantLoading, setAssistantLoading] = useState(false);
  const [assistantResp, setAssistantResp] = useState<AssistantResponse | null>(null);
  const [assistantError, setAssistantError] = useState<string | null>(null);
  const [detailAiReply, setDetailAiReply] = useState<string | null>(null);
  const [detailAiLoading, setDetailAiLoading] = useState(false);

  const handleResourceClick = async (resourceId: string) => {
    setDetailLoading(true);
    setDetailAiReply(null);
    try {
      const data = await apiGet<LearningResource>(`/resources/${resourceId}`);
      setSelectedResource(data);
      setDetailQuality(String(Math.round((data.quality_score ?? 0) * 100)));
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载资源详情失败");
    } finally {
      setDetailLoading(false);
    }
  };

  const handleAskAssistant = async (messageOverride?: string) => {
    const msg = (messageOverride ?? assistantInput).trim();
    if (!msg && selectedIds.length === 0) {
      setAssistantError("请输入问题，或先勾选资源");
      return;
    }
    setAssistantLoading(true);
    setAssistantError(null);
    try {
      const resp = await apiPost<AssistantResponse>("/resources/assistant", {
        message: msg,
        resource_ids: selectedIds,
      });
      setAssistantResp(resp);
      if (messageOverride === undefined) setAssistantInput("");
    } catch (e) {
      setAssistantError(e instanceof Error ? e.message : "助手请求失败");
    } finally {
      setAssistantLoading(false);
    }
  };

  const handleApplyAssistantTag = async (tag: string, ids: string[]) => {
    if (!tag || ids.length === 0) return;
    try {
      const res = await apiPost<{ affected: number; requested: number }>("/resources/library/batch", {
        resource_ids: ids,
        action: "add_tag",
        tag,
      });
      setNotice(`已为 ${res.affected}/${res.requested} 个资源添加标签「${tag}」`);
      loadResources(resources.page);
    } catch (e) {
      setError(e instanceof Error ? e.message : "添加标签失败");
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
      const data = await apiGet<LibraryData>(`/resources/library?${params}`);
      setResources(data);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载资源失败");
    } finally { setLoading(false); }
  }, [userId, filterType, keyword, filterStatus, filterDifficulty, sortBy, tagFilter, subjectFilter, filterSource, workflowFilter]);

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
    setWorkflowFilter("");
    setBatchTag("");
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
  }, [tab]);

  useEffect(() => {
    if (tab === "resources" && userId) loadResources(1);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, filterType, filterStatus, filterDifficulty, filterSource, sortBy, userId]);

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

  const handleBatch = async (action: string, tag?: string) => {
    if (selectedIds.length === 0) return;
    if (action === "add_tag" && !(tag || "").trim()) {
      setError("请输入要添加的标签");
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const body: Record<string, unknown> = { resource_ids: selectedIds, action };
      if (action === "add_tag") body.tag = (tag || "").trim();
      const res = await apiPost<{ affected: number; requested: number }>("/resources/library/batch", body);
      setNotice(`批量操作完成：影响 ${res.affected}/${res.requested} 项`);
      setSelectedIds([]);
      setBatchTag("");
      loadResources(resources.page);
    } catch (e) {
      setError(e instanceof Error ? e.message : "批量操作失败");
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
      setEditContent({ id, value: detail.content || "" });
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载资源内容失败");
    }
  };

  const handleSaveContent = async () => {
    if (!editContent) return;
    setEditContentLoading(true);
    try {
      await apiPatch(`/resources/library/${editContent.id}`, { content: editContent.value });
      setEditContent(null);
      await loadResources(resources.page);
    } catch (e) {
      setError(e instanceof Error ? e.message : "保存失败");
    } finally {
      setEditContentLoading(false);
    }
  };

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
        <button className={`res-lib-tab ${tab === "answers" ? "active" : ""}`} onClick={() => setTab("answers")} type="button">答题记录</button>
        <button className={`res-lib-tab ${tab === "bilibili" ? "active" : ""}`} onClick={() => setTab("bilibili")} type="button">B站视频</button>
        <button className={`res-lib-tab ${tab === "knowledge" ? "active" : ""}`} onClick={() => setTab("knowledge")} type="button">知识库</button>
        <button className={`res-lib-tab ${tab === "workflows" ? "active" : ""}`} onClick={() => setTab("workflows")} type="button">生成记录</button>
        <button className={`res-lib-tab ${tab === "wrong" ? "active" : ""}`} onClick={() => setTab("wrong")} type="button">错题本</button>
        <button className={`res-lib-tab ${tab === "trash" ? "active" : ""}`} onClick={() => setTab("trash")} type="button">回收站{trashItems.length > 0 ? ` (${trashItems.length})` : ""}</button>
      </div>

      {/* Filters */}
      {tab !== "bilibili" && tab !== "workflows" && tab !== "wrong" && tab !== "trash" && (
        <div className="res-lib-filters">
          <input
            className="res-lib-search"
            placeholder={tab === "resources" ? "搜索资源..." : "搜索知识点..."}
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && (tab === "resources" ? loadResources() : loadQuestions())}
          />
          <select className="res-lib-select" value={filterType} onChange={(e) => setFilterType(e.target.value)}>
            <option value="">全部类型</option>
            {tab === "resources"
              ? Object.entries(TYPE_LABELS).map(([v, l]) => <option key={v} value={v}>{l}</option>)
              : Object.entries(QTYPE_LABELS).map(([v, l]) => <option key={v} value={v}>{l}</option>)
            }
          </select>
          {tab === "resources" && (
            <>
              <select className="res-lib-select" value={filterStatus} onChange={(e) => setFilterStatus(e.target.value)}>
                <option value="">全部状态</option>
                {Object.entries(STATUS_LABELS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </select>
              <select className="res-lib-select" value={filterDifficulty} onChange={(e) => setFilterDifficulty(e.target.value)}>
                <option value="">全部难度</option>
                {Object.entries(DIFFICULTY_LABELS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </select>
              <select className="res-lib-select" value={sortBy} onChange={(e) => setSortBy(e.target.value)}>
                <option value="created_at_desc">最新优先</option>
                <option value="created_at_asc">最早优先</option>
                <option value="quality_desc">质量最高</option>
                <option value="title_asc">标题 A-Z</option>
              </select>
              <select className="res-lib-select" value={filterSource} onChange={(e) => setFilterSource(e.target.value)}>
                <option value="">全部来源</option>
                <option value="generated">系统生成</option>
                <option value="upload">导入</option>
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
            </>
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
          <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => handleBatchExport()} type="button">批量导出ZIP</button>
          <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => setSelectedIds([])} type="button">取消选择</button>
        </div>
      )}

      {error && <div className="res-lib-error">{error}</div>}
      {notice && (
        <div className="res-lib-card-meta" style={{ marginBottom: 10, color: "#16a34a" }}>{notice}</div>
      )}
      {loading && <div className="res-lib-loading"><Spinner /></div>}

      {/* Library assistant (agent) */}
      {tab === "resources" && (
        <div className="res-lib-card" style={{ marginBottom: 12 }}>
          <div className="res-lib-card-top">
            <span className="res-lib-type" style={{ background: "#eef2ff", color: "#2563eb" }}>🤖 资源助手</span>
            <span className="res-lib-kp">
              搜索资源 · 资源概览 · 总结内容 · 推荐标签{selectedIds.length > 0 ? `（已选 ${selectedIds.length} 项）` : ""}
            </span>
          </div>
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 8 }}>
            {[
              { label: "概览我的资源", msg: "概览我的资源" },
              { label: "检查重复/低质量资源", msg: "检查重复和低质量资源" },
              { label: "总结选中资源", msg: "总结选中的资源" },
              { label: "为选中资源推荐标签", msg: "为选中的资源推荐标签" },
            ].map((q) => (
              <button
                key={q.msg}
                type="button"
                className="res-lib-delete"
                style={{ color: "#2563eb" }}
                onClick={() => void handleAskAssistant(q.msg)}
                disabled={assistantLoading}
              >
                {q.label}
              </button>
            ))}
          </div>
          <div style={{ display: "flex", gap: 8, marginTop: 8 }}>
            <input
              className="res-lib-search"
              style={{ flex: 1 }}
              placeholder="问我：找一下关于排序的资源 / 快速排序的思想是什么？"
              value={assistantInput}
              onChange={(e) => setAssistantInput(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter") void handleAskAssistant(); }}
            />
            <button
              className="res-lib-upload-submit"
              type="button"
              onClick={() => void handleAskAssistant()}
              disabled={assistantLoading || (!assistantInput.trim() && selectedIds.length === 0)}
            >
              {assistantLoading ? "思考中..." : "问助手"}
            </button>
          </div>
          {assistantError && <div className="res-lib-error" style={{ marginTop: 6 }}>{assistantError}</div>}
          {assistantResp && (
            <div style={{ marginTop: 10 }}>
              <div className="res-lib-card-meta" style={{ whiteSpace: "pre-wrap", lineHeight: 1.6 }}>
                {assistantResp.reply}
              </div>
              {assistantResp.results && assistantResp.results.length > 0 && (
                <div style={{ display: "flex", flexDirection: "column", gap: 4, marginTop: 8, alignItems: "flex-start" }}>
                  {assistantResp.results.slice(0, 8).map((r) => (
                    <button
                      key={r.resource_id}
                      type="button"
                      className="res-lib-delete"
                      style={{ textAlign: "left", color: "var(--text-secondary)" }}
                      onClick={() => void handleResourceClick(r.resource_id)}
                    >
                      《{r.title}》 · {r.knowledge_point} · {STATUS_LABELS[r.status] || r.status}
                    </button>
                  ))}
                </div>
              )}
              {assistantResp.suggestions && assistantResp.suggestions.map((s) => s.tags.length > 0 && (
                <div key={s.resource_id} style={{ marginTop: 6, display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                  <span className="res-lib-card-meta">《{s.title}》建议：</span>
                  {s.tags.map((t) => (
                    <button
                      key={t}
                      type="button"
                      className="res-lib-delete"
                      style={{ color: "#2563eb" }}
                      onClick={() => void handleApplyAssistantTag(t, [s.resource_id])}
                    >
                      + {t}
                    </button>
                  ))}
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Upload section */}
      {tab === "resources" && (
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
          </div>
          {uploadPreview && (
            <div className="res-lib-card" style={{ marginBottom: 10 }}>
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
        </>
      )}

      {/* Quick resource generation */}
      {tab === "resources" && (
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

      {/* PPT generation */}
      {tab === "resources" && (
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
                <div className="res-lib-card-title">{r.title}</div>
                <div className="res-lib-card-meta">
                  {DIFFICULTY_LABELS[r.difficulty] || r.difficulty} · 质量 {Math.round(r.quality_score * 100)}%
                  {r.current_version && r.current_version > 1 ? ` · v${r.current_version}` : ""}
                  {r.source_origin ? ` · 来源文件 ${r.source_origin}` : ""}
                  {r.workflow_id ? ` · 批次 ${r.workflow_id.slice(0, 8)}` : ""}
                  {r.created_at && ` · ${new Date(r.created_at).toLocaleDateString()}`}
                </div>
                {r.tags && r.tags.length > 0 && (
                  <div className="res-lib-card-meta">{r.tags.map((t) => `#${t}`).join("  ")}</div>
                )}
                <div style={{ display: "flex", gap: 6, marginTop: 8, flexWrap: "wrap", alignItems: "center" }} onClick={(e) => e.stopPropagation()}>
                  <label style={{ display: "flex", alignItems: "center", gap: 4, fontSize: 12, color: "#9ca3af", cursor: "pointer" }}>
                    <input type="checkbox" checked={selectedIds.includes(r.resource_id)} onChange={() => toggleSelect(r.resource_id)} />
                    选择
                  </label>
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
                    <button
                      className="res-lib-delete"
                      style={{ color: "#2563eb" }}
                      onClick={() => setWorkflowFilter(r.workflow_id || "")}
                      type="button"
                    >
                      同批次
                    </button>
                  )}
                  <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => handleRegenerate(r.resource_id)} type="button">重新生成</button>
                  <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => setTagEdit({ id: r.resource_id, value: (r.tags || []).join(",") })} type="button">标签</button>
                  <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => void startEditContent(r.resource_id)} type="button">编辑</button>
                  <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => handleShowVersions(r.resource_id)} type="button">版本</button>
                  <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => handleExport(r.resource_id, "md")} type="button">导出MD</button>
                  <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => handleExport(r.resource_id, "json")} type="button">导出JSON</button>
                  <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => handleExport(r.resource_id, "docx")} type="button">导出Word</button>
                  <button className="res-lib-delete" onClick={() => handleDeleteResource(r.resource_id)} type="button">删除</button>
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

      {/* Content edit overlay */}
      {editContent && (
        <div className="res-lib-detail-overlay" onClick={() => setEditContent(null)} role="button" tabIndex={0} onKeyDown={(e) => e.key === "Escape" && setEditContent(null)}>
          <div className="res-lib-detail" onClick={(e) => e.stopPropagation()}>
            <div className="res-lib-detail-header">
              <strong>编辑资源内容（保存为新版本）</strong>
              <button className="res-lib-detail-close" onClick={() => setEditContent(null)} type="button">✕</button>
            </div>
            <div className="res-lib-detail-body">
              <textarea
                value={editContent.value}
                onChange={(e) => setEditContent({ ...editContent, value: e.target.value })}
                style={{ width: "100%", minHeight: 300, fontSize: 13 }}
              />
              <div style={{ marginTop: 8 }}>
                <button className="btn-primary" onClick={() => void handleSaveContent()} disabled={editContentLoading} type="button">
                  {editContentLoading ? "保存中..." : "保存（生成新版本）"}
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
  const [stats, setStats] = useState<{ total_chunks: number; documents: number }>({ total_chunks: 0, documents: 0 });
  const [uploading, setUploading] = useState(false);
  const [uploadTitle, setUploadTitle] = useState("");
  const [uploadSubject, setUploadSubject] = useState("通用");
  const [loading, setLoading] = useState(true);
  const fileRef = { current: null as HTMLInputElement | null };

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [docsData, statsData] = await Promise.all([
        apiGet<Array<{ title: string; subject: string; source: string; chunk_count: number; tags: string[] }>>("/knowledge/my-documents"),
        apiGet<{ total_chunks: number; documents: number }>("/knowledge/my-stats"),
      ]);
      setDocs(docsData);
      setStats(statsData);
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
