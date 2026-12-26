import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { apiGet, apiPost, apiDelete, getFriendlyError } from "../api/client";
import { useAppContext } from "../context/AppContext";
import { useRecordLearning } from "../hooks/useRecordLearning";
import { Spinner } from "../components/common/Spinner";

interface Question {
  id: string;
  question_type: string;
  stem: string;
  options?: string[];
  answer?: string;
  explanation?: string;
  difficulty_level?: string;
  knowledge_point?: string;
}

interface GradeResult {
  score: number;
  is_correct: boolean | null;
  feedback: string;
  key_points_hit?: string[];
  key_points_missed?: string[];
  _grading_method?: string;
}

interface ReviewItem {
  knowledge_point: string;
  due: string;
  is_new: boolean;
  reps: number;
  lapses: number;
  stability: number;
  difficulty: number;
  retrievability: number;
  last_rating: number;
}

interface ReviewStats {
  total_cards: number;
  due_now: number;
  overdue: number;
  avg_stability: number;
  avg_difficulty: number;
  new_available: number;
  next_review?: string;
}

const RATING_BUTTONS = [
  { value: 1, label: "重来", hint: "完全忘记", color: "#dc2626" },
  { value: 2, label: "困难", hint: "想起来了", color: "#d97706" },
  { value: 3, label: "良好", hint: "正常回忆", color: "#2563eb" },
  { value: 4, label: "简单", hint: "轻松记住", color: "#16a34a" },
];

const TYPE_LABELS: Record<string, string> = {
  choice: "选择题",
  blank: "填空题",
  short_answer: "简答题",
  programming: "编程题",
  case_analysis: "案例分析",
};

interface PracticeSessionData {
  filterType: string;
  filterDifficulty: string;
  filterKP: string;
  currentIdx: number;
  answers: Array<{ questionId: string; correct: boolean; score: number }>;
  savedAt: string;
}

const PRACTICE_SESSION_KEY = "practice_session_v1";

function readPracticeSession(): PracticeSessionData | null {
  try {
    const raw = localStorage.getItem(PRACTICE_SESSION_KEY);
    if (!raw) return null;
    const s = JSON.parse(raw);
    if (!s || typeof s !== "object" || !Array.isArray(s.answers)) return null;
    if (typeof s.filterKP !== "string" || typeof s.currentIdx !== "number") return null;
    return s;
  } catch {
    return null;
  }
}

function writePracticeSession(data: PracticeSessionData): void {
  try {
    localStorage.setItem(PRACTICE_SESSION_KEY, JSON.stringify(data));
  } catch { /* ignore */ }
}

function clearPracticeSession(): void {
  try {
    localStorage.removeItem(PRACTICE_SESSION_KEY);
  } catch { /* ignore */ }
}

export function PracticePage() {
  const { state, dispatch } = useAppContext();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const recordLearning = useRecordLearning();
  const resultsSavedRef = useRef(false);
  const [initialSession] = useState<PracticeSessionData | null>(() => readPracticeSession());
  const [restoreNotice, setRestoreNotice] = useState<string | null>(null);
  const prevFiltersRef = useRef<string | null>(null);
  const [questions, setQuestions] = useState<Question[]>([]);
  const [loading, setLoading] = useState(true);
  const [currentIdx, setCurrentIdx] = useState<number>(() => initialSession?.currentIdx ?? 0);
  const [userAnswer, setUserAnswer] = useState("");
  const [selectedOption, setSelectedOption] = useState<string | null>(null);
  const [gradeResult, setGradeResult] = useState<GradeResult | null>(null);
  const [grading, setGrading] = useState(false);
  const [answers, setAnswers] = useState<Array<{ questionId: string; correct: boolean; score: number }>>(() => initialSession?.answers ?? []);
  const [showSummary, setShowSummary] = useState(false);
  const [filterType, setFilterType] = useState<string>(() => initialSession?.filterType ?? "");
  const [filterDifficulty, setFilterDifficulty] = useState<string>(() => initialSession?.filterDifficulty ?? "");
  const [filterKP, setFilterKP] = useState<string>(() => searchParams.get("knowledge_point") || initialSession?.filterKP || "");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [tab, setTab] = useState<"practice" | "manage" | "review">(() => (searchParams.get("tab") === "review" ? "review" : "practice"));
  const [selectedQuestionDetail, setSelectedQuestionDetail] = useState<Question | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [generateError, setGenerateError] = useState<string | null>(null);

  // Question management state
  const [manageQuestions, setManageQuestions] = useState<Question[]>([]);
  const [manageLoading, setManageLoading] = useState(false);
  const [createForm, setCreateForm] = useState({ question_type: "choice", stem: "", options: ["", "", "", ""], answer: "", explanation: "", knowledge_point: "", difficulty_level: "medium" });
  const [creating, setCreating] = useState(false);
  const [manageError, setManageError] = useState<string | null>(null);

  // Spaced-repetition review state
  const [reviewItems, setReviewItems] = useState<ReviewItem[]>([]);
  const [reviewStats, setReviewStats] = useState<ReviewStats | null>(null);
  const [reviewLoading, setReviewLoading] = useState(false);
  const [reviewIdx, setReviewIdx] = useState(0);
  const [reviewQuestion, setReviewQuestion] = useState<Question | null>(null);
  const [reviewQLoading, setReviewQLoading] = useState(false);
  const [reviewQError, setReviewQError] = useState<string | null>(null);
  const [reviewRevealed, setReviewRevealed] = useState(false);
  const [reviewRating, setReviewRating] = useState(false);
  const [reviewGenerating, setReviewGenerating] = useState(false);
  const [reviewDone, setReviewDone] = useState(false);
  const [reviewError, setReviewError] = useState<string | null>(null);
  const [reviewLastInterval, setReviewLastInterval] = useState<number | null>(null);

  const loadManageQuestions = useCallback(async () => {
    setManageLoading(true);
    setManageError(null);
    try {
      const res = await apiGet<{ questions: Question[]; total: number }>("/resources/questions/list?page_size=50");
      setManageQuestions(res.questions ?? []);
    } catch (e) {
      setManageError(e instanceof Error ? e.message : "加载失败");
    } finally {
      setManageLoading(false);
    }
  }, []);

  useEffect(() => {
    if (tab === "manage") loadManageQuestions();
  }, [tab, loadManageQuestions]);

  const handleCreateQuestion = useCallback(async () => {
    if (!createForm.stem.trim() || !createForm.answer.trim()) return;
    setCreating(true);
    setManageError(null);
    try {
      await apiPost("/resources/questions", {
        question_type: createForm.question_type,
        stem: createForm.stem,
        options: createForm.question_type === "choice" ? createForm.options.filter((o) => o.trim()) : [],
        answer: createForm.answer,
        explanation: createForm.explanation,
        knowledge_point: createForm.knowledge_point,
        difficulty_level: createForm.difficulty_level,
        subject: state.profile?.learning_goal?.target_course || "通用",
      });
      setCreateForm({ question_type: "choice", stem: "", options: ["", "", "", ""], answer: "", explanation: "", knowledge_point: "", difficulty_level: "medium" });
      loadManageQuestions();
    } catch (e) {
      setManageError(e instanceof Error ? e.message : "创建失败");
    } finally {
      setCreating(false);
    }
  }, [createForm, state.profile, loadManageQuestions]);

  const handleDeleteQuestion = useCallback(async (id: string) => {
    try {
      await apiDelete(`/resources/questions/${id}`);
      setManageQuestions((prev) => prev.filter((q) => q.id !== id));
    } catch (e) {
      setManageError(e instanceof Error ? e.message : "删除失败");
    }
  }, []);

  const handleViewQuestionDetail = useCallback(async (id: string) => {
    setDetailLoading(true);
    try {
      const detail = await apiGet<Question>(`/resources/questions/${id}`);
      setSelectedQuestionDetail(detail);
    } catch (e) {
      setManageError(e instanceof Error ? e.message : "加载题目详情失败");
    } finally {
      setDetailLoading(false);
    }
  }, []);

  useEffect(() => {
    if (tab !== "practice") return;
    setLoading(true);
    setLoadError(null);
    const params = new URLSearchParams();
    if (filterType) params.set("question_type", filterType);
    if (filterDifficulty) params.set("difficulty", filterDifficulty);
    if (filterKP) params.set("knowledge_point", filterKP);
    params.set("page_size", "20");
    apiGet<{ questions: Question[]; total: number }>(`/resources/questions/list?${params}`)
      .then((res) => { setQuestions(res.questions ?? []); setLoadError(null); })
      .catch((err) => { setQuestions([]); setLoadError(err instanceof Error ? getFriendlyError(err.message) : "加载题目失败"); })
      .finally(() => setLoading(false));
  }, [tab, filterType, filterDifficulty, filterKP]);

  useEffect(() => {
    const key = `${filterType}|${filterDifficulty}|${filterKP}`;
    if (prevFiltersRef.current === null) {
      prevFiltersRef.current = key;
      return;
    }
    if (prevFiltersRef.current !== key) {
      prevFiltersRef.current = key;
      setCurrentIdx(0);
      setAnswers([]);
      setShowSummary(false);
      setGradeResult(null);
      setUserAnswer("");
      setSelectedOption(null);
      setRestoreNotice(null);
      resultsSavedRef.current = false;
      clearPracticeSession();
    }
  }, [filterType, filterDifficulty, filterKP]);

  useEffect(() => {
    if (tab !== "practice" || loading || questions.length === 0 || !initialSession) return;
    if (initialSession.filterType !== filterType || initialSession.filterDifficulty !== filterDifficulty || initialSession.filterKP !== filterKP) return;
    if (currentIdx > 0 && currentIdx < questions.length) {
      setRestoreNotice(`已恢复上次练习进度（第 ${currentIdx + 1} / ${questions.length} 题，上次练习于 ${new Date(initialSession.savedAt).toLocaleString()}）`);
    } else if (currentIdx >= questions.length) {
      setCurrentIdx(0);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, loading, questions.length]);

  useEffect(() => {
    if (tab !== "practice" || loading || questions.length === 0 || showSummary) return;
    writePracticeSession({
      filterType,
      filterDifficulty,
      filterKP,
      currentIdx,
      answers,
      savedAt: new Date().toISOString(),
    });
  }, [tab, loading, questions.length, filterType, filterDifficulty, filterKP, currentIdx, answers, showSummary]);

  const currentQuestion = questions[currentIdx];

  const handleSubmit = useCallback(async () => {
    if (!currentQuestion || !state.user) return;
    const answer = currentQuestion.question_type === "choice" ? (selectedOption ?? "") : userAnswer.trim();
    if (!answer) return;

    setGrading(true);
    try {
      const result = await apiPost<GradeResult>("/resources/grade", {
        user_id: state.user.id,
        question_id: currentQuestion.id,
        question_type: currentQuestion.question_type,
        stem: currentQuestion.stem,
        standard_answer: currentQuestion.answer ?? "",
        user_answer: answer,
        explanation: currentQuestion.explanation,
        knowledge_point: currentQuestion.knowledge_point,
      });
      setGradeResult(result);
      setAnswers((prev) => [...prev, {
        questionId: currentQuestion.id,
        correct: result.is_correct === true,
        score: result.score,
      }]);
    } catch {
      setGradeResult({ score: 0, is_correct: null, feedback: "评分失败，请重试" });
    } finally {
      setGrading(false);
    }
  }, [currentQuestion, state.user, userAnswer, selectedOption]);

  const handleNext = useCallback(() => {
    setUserAnswer("");
    setSelectedOption(null);
    setGradeResult(null);
    if (currentIdx + 1 >= questions.length) {
      setShowSummary(true);
      clearPracticeSession();
    } else {
      setCurrentIdx((prev) => prev + 1);
    }
  }, [currentIdx, questions.length]);

  const handleRestart = useCallback(() => {
    setCurrentIdx(0);
    setAnswers([]);
    setShowSummary(false);
    setUserAnswer("");
    setSelectedOption(null);
    setGradeResult(null);
    setRestoreNotice(null);
    clearPracticeSession();
    resultsSavedRef.current = false;
  }, []);

  const handleAutoGenerate = useCallback(async () => {
    const kp = filterKP.trim() || state.profile?.knowledge_profile?.weak_topics?.[0] || "";
    if (!kp) {
      setGenerateError("请输入知识点或系统需有薄弱知识点记录");
      return;
    }
    setGenerating(true);
    setGenerateError(null);
    try {
      await apiPost("/resources/questions/generate", {
        knowledge_point: kp,
        subject: state.profile?.learning_goal?.target_course || "通用",
        overall_level: state.profile?.knowledge_profile?.overall_level || "beginner",
      });
      // Reload questions
      const params = new URLSearchParams();
      if (filterType) params.set("question_type", filterType);
      if (filterDifficulty) params.set("difficulty", filterDifficulty);
      params.set("knowledge_point", kp);
      params.set("page_size", "20");
      const res = await apiGet<{ questions: Question[]; total: number }>(`/resources/questions/list?${params}`);
      setQuestions(res.questions ?? []);
      setFilterKP(kp);
    } catch (e) {
      setGenerateError(e instanceof Error ? e.message : "生成失败");
    } finally {
      setGenerating(false);
    }
  }, [filterKP, filterType, filterDifficulty, state.profile]);

  const autoRanRef = useRef(false);
  useEffect(() => {
    if (autoRanRef.current) return;
    if (searchParams.get("auto") === "1" && filterKP.trim()) {
      autoRanRef.current = true;
      void handleAutoGenerate();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams]);

  const loadReviews = useCallback(async () => {
    setReviewLoading(true);
    setReviewError(null);
    try {
      const data = await apiGet<{ items: ReviewItem[]; stats: ReviewStats }>("/reviews/due?limit=20&include_new=true");
      const items = data.items ?? [];
      setReviewItems(items);
      setReviewStats(data.stats ?? null);
      setReviewIdx(0);
      setReviewLastInterval(null);
      setReviewDone(items.length === 0);
    } catch (e) {
      setReviewError(e instanceof Error ? getFriendlyError(e.message) : "加载复习计划失败");
    } finally {
      setReviewLoading(false);
    }
  }, []);

  useEffect(() => {
    if (tab === "review") void loadReviews();
  }, [tab, loadReviews]);

  const currentReview = reviewItems[reviewIdx];
  const fetchReviewQuestion = useCallback(async (kp: string): Promise<Question | null> => {
    const res = await apiGet<{ questions: Question[] }>(
      `/resources/questions/list?knowledge_point=${encodeURIComponent(kp)}&page_size=5`
    );
    return (res.questions ?? [])[0] ?? null;
  }, []);

  useEffect(() => {
    if (tab !== "review" || !currentReview) return;
    let cancelled = false;
    setReviewQLoading(true);
    setReviewQError(null);
    setReviewQuestion(null);
    setReviewRevealed(false);
    fetchReviewQuestion(currentReview.knowledge_point)
      .then((q) => { if (!cancelled) setReviewQuestion(q); })
      .catch((e) => { if (!cancelled) setReviewQError(e instanceof Error ? e.message : "加载题目失败"); })
      .finally(() => { if (!cancelled) setReviewQLoading(false); });
    return () => { cancelled = true; };
  }, [tab, currentReview, fetchReviewQuestion]);

  const handleReviewGenerateQuestion = useCallback(async () => {
    if (!currentReview) return;
    setReviewGenerating(true);
    setReviewQError(null);
    const kp = currentReview.knowledge_point;
    try {
      await apiPost("/resources/questions/generate", {
        knowledge_point: kp,
        subject: state.profile?.learning_goal?.target_course || "通用",
        overall_level: state.profile?.knowledge_profile?.overall_level || "beginner",
      });
      const q = await fetchReviewQuestion(kp);
      setReviewQuestion(q);
      if (!q) setReviewQError("已生成但未查到题目，请重试");
    } catch (e) {
      setReviewQError(e instanceof Error ? e.message : "生成题目失败");
    } finally {
      setReviewGenerating(false);
    }
  }, [currentReview, fetchReviewQuestion, state.profile]);

  const handleRateReview = useCallback(async (rating: number) => {
    if (!currentReview || reviewRating) return;
    setReviewRating(true);
    setReviewError(null);
    try {
      const res = await apiPost<{ interval_days: number }>("/reviews/rate", {
        knowledge_point: currentReview.knowledge_point,
        rating,
      });
      setReviewLastInterval(res.interval_days);
      if (reviewIdx + 1 >= reviewItems.length) {
        setReviewDone(true);
      } else {
        setReviewIdx((i) => i + 1);
      }
      apiGet<{ stats: ReviewStats }>("/reviews/summary")
        .then((s) => setReviewStats(s.stats))
        .catch(() => {});
    } catch (e) {
      setReviewError(e instanceof Error ? getFriendlyError(e.message) : "评分保存失败");
    } finally {
      setReviewRating(false);
    }
  }, [currentReview, reviewRating, reviewIdx, reviewItems.length]);

  if (loading && tab === "practice") return <div className="page-center"><Spinner /></div>;

  if (tab === "manage") {
    return (
      <div className="practice-page">
        <div className="practice-header">
          <h2>题库管理</h2>
          <div className="practice-filters">
            <button type="button" className="practice-btn-next" onClick={() => setTab("review")}>复习计划</button>
            <button type="button" className="practice-btn-next" onClick={() => setTab("practice")}>返回练习</button>
          </div>
        </div>

        {manageError && <div className="page-error">{manageError}</div>}

        {/* Create form */}
        <div className="practice-question" style={{ marginBottom: 24 }}>
          <h3>新建题目</h3>
          <div style={{ display: "flex", gap: 8, marginBottom: 12 }}>
            <select value={createForm.question_type} onChange={(e) => setCreateForm((f) => ({ ...f, question_type: e.target.value }))}>
              <option value="choice">选择题</option>
              <option value="blank">填空题</option>
              <option value="short_answer">简答题</option>
              <option value="programming">编程题</option>
            </select>
            <select value={createForm.difficulty_level} onChange={(e) => setCreateForm((f) => ({ ...f, difficulty_level: e.target.value }))}>
              <option value="easy">简单</option>
              <option value="medium">中等</option>
              <option value="hard">困难</option>
            </select>
            <input placeholder="知识点" value={createForm.knowledge_point} onChange={(e) => setCreateForm((f) => ({ ...f, knowledge_point: e.target.value }))} style={{ flex: 1 }} />
          </div>
          <textarea className="practice-input" rows={2} placeholder="题干" value={createForm.stem} onChange={(e) => setCreateForm((f) => ({ ...f, stem: e.target.value }))} />
          {createForm.question_type === "choice" && (
            <div className="practice-options" style={{ marginTop: 8 }}>
              {createForm.options.map((opt, i) => (
                <input key={i} className="practice-input" placeholder={`选项 ${String.fromCharCode(65 + i)}`} value={opt} onChange={(e) => setCreateForm((f) => { const opts = [...f.options]; opts[i] = e.target.value; return { ...f, options: opts }; })} />
              ))}
            </div>
          )}
          <div style={{ display: "flex", gap: 8, marginTop: 8 }}>
            <input className="practice-input" placeholder="正确答案" value={createForm.answer} onChange={(e) => setCreateForm((f) => ({ ...f, answer: e.target.value }))} style={{ flex: 1 }} />
            <input className="practice-input" placeholder="解析（可选）" value={createForm.explanation} onChange={(e) => setCreateForm((f) => ({ ...f, explanation: e.target.value }))} style={{ flex: 2 }} />
          </div>
          <button type="button" className="practice-btn-submit" onClick={handleCreateQuestion} disabled={creating || !createForm.stem.trim() || !createForm.answer.trim()} style={{ marginTop: 8 }}>
            {creating ? "创建中..." : "创建题目"}
          </button>
        </div>

        {/* Question list */}
        {manageLoading ? <Spinner /> : (
          <div className="practice-summary-detail">
            {manageQuestions.map((q) => (
              <div key={q.id} className="practice-result-item" style={{ alignItems: "flex-start" }}>
                <div style={{ flex: 1 }}>
                  <span className="practice-type">{TYPE_LABELS[q.question_type] ?? q.question_type}</span>
                  {q.knowledge_point && <span className="practice-kp">{q.knowledge_point}</span>}
                  <div className="practice-stem" style={{ marginTop: 4 }}>{q.stem.length > 80 ? q.stem.slice(0, 80) + "..." : q.stem}</div>
                </div>
                <button type="button" className="practice-btn-next" onClick={() => handleViewQuestionDetail(q.id)} style={{ marginLeft: 8 }}>详情</button>
                <button type="button" className="practice-btn-next" onClick={() => handleDeleteQuestion(q.id)} style={{ marginLeft: 8 }}>删除</button>
              </div>
            ))}
            {manageQuestions.length === 0 && <p className="res-lib-empty">暂无题目</p>}
          </div>
        )}

        {/* Question detail overlay */}
        {selectedQuestionDetail && (
          <div className="res-lib-detail-overlay" onClick={() => setSelectedQuestionDetail(null)} role="button" tabIndex={0} onKeyDown={(e) => e.key === "Escape" && setSelectedQuestionDetail(null)}>
            <div className="res-lib-detail" onClick={(e) => e.stopPropagation()}>
              <div className="res-lib-detail-header">
                <div>
                  <span className="practice-type">{TYPE_LABELS[selectedQuestionDetail.question_type] ?? selectedQuestionDetail.question_type}</span>
                  {selectedQuestionDetail.knowledge_point && <span className="practice-kp">{selectedQuestionDetail.knowledge_point}</span>}
                </div>
                <button className="res-lib-detail-close" onClick={() => setSelectedQuestionDetail(null)} type="button">✕</button>
              </div>
              <div className="res-lib-detail-body">
                <div className="practice-stem">{selectedQuestionDetail.stem}</div>
                {selectedQuestionDetail.options && selectedQuestionDetail.options.length > 0 && (
                  <div className="practice-options">
                    {selectedQuestionDetail.options.map((opt, i) => (
                      <div key={i} className="practice-option">
                        <span className="practice-option-letter">{String.fromCharCode(65 + i)}</span>
                        <span>{opt}</span>
                      </div>
                    ))}
                  </div>
                )}
                {selectedQuestionDetail.answer && (
                  <div style={{ marginTop: 12 }}>
                    <strong>正确答案：</strong> {typeof selectedQuestionDetail.answer === "string" ? selectedQuestionDetail.answer : JSON.stringify(selectedQuestionDetail.answer)}
                  </div>
                )}
                {selectedQuestionDetail.explanation && (
                  <details style={{ marginTop: 8 }}>
                    <summary>解析</summary>
                    <p>{selectedQuestionDetail.explanation}</p>
                  </details>
                )}
              </div>
            </div>
          </div>
        )}
        {detailLoading && <div className="res-lib-loading"><Spinner /></div>}
      </div>
    );
  }

  if (tab === "review") {
    const total = reviewItems.length;
    return (
      <div className="practice-page">
        <div className="practice-header">
          <h2>🧠 复习计划</h2>
          <div className="practice-filters">
            <button type="button" className="practice-btn-next" onClick={() => setTab("practice")}>返回练习</button>
            <button
              type="button"
              className="practice-btn-next"
              onClick={() => {
                fetch("/api/v1/reviews/export-anki", { headers: { Authorization: `Bearer ${localStorage.getItem("autolearning_access_token") || ""}` } })
                  .then((r) => { if (!r.ok) throw new Error("导出失败"); return r.blob(); })
                  .then((blob) => {
                    const a = document.createElement("a");
                    a.href = URL.createObjectURL(blob);
                    a.download = "autolearning_anki_cards.txt";
                    document.body.appendChild(a);
                    a.click();
                    a.remove();
                    URL.revokeObjectURL(a.href);
                  })
                  .catch(() => {});
              }}
            >
              导出 Anki
            </button>
            <button type="button" className="practice-btn-next" onClick={() => loadReviews()} disabled={reviewLoading}>刷新</button>
          </div>
        </div>

        {reviewError && <div className="page-error">{reviewError}</div>}

        {reviewStats && (
          <div className="practice-summary-stats" style={{ marginBottom: 16 }}>
            <div className="practice-stat">
              <span className="practice-stat-value">{reviewStats.due_now}</span>
              <span className="practice-stat-label">今日待复习</span>
            </div>
            <div className="practice-stat">
              <span className="practice-stat-value">{reviewStats.new_available}</span>
              <span className="practice-stat-label">新卡片</span>
            </div>
            <div className="practice-stat">
              <span className="practice-stat-value">{reviewStats.total_cards}</span>
              <span className="practice-stat-label">已学卡片</span>
            </div>
            <div className="practice-stat">
              <span className="practice-stat-value">{reviewStats.avg_stability}</span>
              <span className="practice-stat-label">平均记忆稳定度(天)</span>
            </div>
          </div>
        )}

        {reviewLoading ? (
          <div className="page-center"><Spinner /></div>
        ) : reviewDone || !currentReview ? (
          <div className="practice-empty">
            <h2>今日复习完成 🎉</h2>
            <p>
              {reviewLastInterval != null
                ? `上一张卡片已按 FSRS 安排 ${reviewLastInterval} 天后再次复习。`
                : "当前没有到期的复习卡片。完成练习或问答后，薄弱知识点会自动进入复习队列。"}
            </p>
            <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
              <button type="button" className="practice-btn-next" onClick={() => loadReviews()}>重新加载</button>
              <button type="button" className="practice-btn-next" onClick={() => setTab("practice")}>返回练习</button>
            </div>
          </div>
        ) : (
          <>
            <div className="practice-progress">
              <div className="practice-progress-bar">
                <div className="practice-progress-fill" style={{ width: `${((reviewIdx + 1) / total) * 100}%` }} />
              </div>
              <span>{reviewIdx + 1} / {total}</span>
            </div>

            <div className="practice-question">
              <div className="practice-question-meta">
                <span className="practice-type">{currentReview.is_new ? "新卡片" : `第 ${currentReview.reps + 1} 次复习`}</span>
                <span className="practice-kp">{currentReview.knowledge_point}</span>
                {!currentReview.is_new && (
                  <span className="practice-diff">记忆保持率 {Math.round(currentReview.retrievability * 100)}%</span>
                )}
              </div>

              {reviewQLoading ? (
                <p className="res-lib-empty">正在加载练习题...</p>
              ) : reviewQuestion ? (
                <>
                  <div className="practice-stem">{reviewQuestion.stem}</div>
                  {reviewQuestion.question_type === "choice" && reviewQuestion.options && (
                    <div className="practice-options">
                      {reviewQuestion.options.map((opt, i) => (
                        <div key={i} className="practice-option">
                          <span className="practice-option-letter">{String.fromCharCode(65 + i)}</span>
                          <span>{opt}</span>
                        </div>
                      ))}
                    </div>
                  )}
                </>
              ) : (
                <p className="res-lib-empty">
                  该知识点暂无练习题，可先凭回忆自评，或让 AI 生成一道题。
                </p>
              )}

              {reviewQError && (
                <div className="page-error" style={{ marginTop: 8 }}>
                  {reviewQError}
                  <button type="button" className="practice-btn-next" onClick={handleReviewGenerateQuestion} disabled={reviewGenerating} style={{ marginLeft: 8 }}>
                    {reviewGenerating ? "生成中..." : "AI 生成题目"}
                  </button>
                </div>
              )}

              {!reviewQuestion && !reviewQLoading && !reviewQError && (
                <button type="button" className="practice-btn-next" onClick={handleReviewGenerateQuestion} disabled={reviewGenerating} style={{ marginTop: 8 }}>
                  {reviewGenerating ? "生成中..." : "AI 生成题目"}
                </button>
              )}

              {!reviewRevealed ? (
                <button type="button" className="practice-btn-submit" onClick={() => setReviewRevealed(true)} style={{ marginTop: 12 }}>
                  显示答案
                </button>
              ) : (
                <>
                  {reviewQuestion && (
                    <div className="practice-feedback">
                      <div style={{ marginTop: 8 }}>
                        <strong>正确答案：</strong>{" "}
                        {typeof reviewQuestion.answer === "string" ? reviewQuestion.answer : JSON.stringify(reviewQuestion.answer)}
                      </div>
                      {reviewQuestion.explanation && (
                        <details className="practice-explanation">
                          <summary>查看解析</summary>
                          <p>{reviewQuestion.explanation}</p>
                        </details>
                      )}
                    </div>
                  )}
                  <div style={{ marginTop: 12 }}>
                    <div style={{ marginBottom: 8, fontSize: 13 }}>回忆效果如何？系统将用 FSRS 算法安排下次复习时间：</div>
                    <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                      {RATING_BUTTONS.map((b) => (
                        <button
                          key={b.value}
                          type="button"
                          onClick={() => handleRateReview(b.value)}
                          disabled={reviewRating}
                          style={{
                            padding: "8px 16px", borderRadius: 8, border: `1px solid ${b.color}`,
                            background: "#fff", color: b.color, cursor: "pointer", fontWeight: 600,
                          }}
                          title={b.hint}
                        >
                          {b.label}
                          <span style={{ fontWeight: 400, fontSize: 12, marginLeft: 4 }}>({b.hint})</span>
                        </button>
                      ))}
                    </div>
                  </div>
                </>
              )}
            </div>
          </>
        )}
      </div>
    );
  }

  if (questions.length === 0) {
    return (
      <div className="practice-page">
        <div className="practice-empty">
          <h2>📝 练习模式</h2>
          <p>{loadError || "题库暂无题目。可以为薄弱知识点自动生成练习题。"}</p>
          {generateError && <div className="page-error" style={{ marginTop: 8 }}>{generateError}</div>}
          <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
            <input
              placeholder="输入知识点（留空用薄弱点）"
              value={filterKP}
              onChange={(e) => setFilterKP(e.target.value)}
              className="practice-filter-kp"
            />
            <button type="button" className="practice-btn-submit" onClick={handleAutoGenerate} disabled={generating}>
              {generating ? "生成中..." : "AI 生成题目"}
            </button>
          </div>
          <button type="button" className="practice-btn-next" onClick={() => setTab("manage")} style={{ marginTop: 12 }}>去题库管理</button>
          <button type="button" className="practice-btn-next" onClick={() => setTab("review")} style={{ marginTop: 12, marginLeft: 8 }}>复习计划</button>
        </div>
      </div>
    );
  }

  if (showSummary) {
    const correctCount = answers.filter((a) => a.correct).length;
    const avgScore = answers.length > 0 ? Math.round(answers.reduce((s, a) => s + a.score, 0) / answers.length) : 0;

    // Save practice results to backend (once)
    if (!resultsSavedRef.current && answers.length > 0) {
      resultsSavedRef.current = true;
      const kp = filterKP || questions[0]?.knowledge_point || "通用";
      recordLearning({
        knowledge_point: kp,
        resource_type: "quiz",
        score: correctCount / answers.length,
        wrong_points: answers.filter((a) => !a.correct).map((a) => a.questionId),
      }).then(() => {
        // Refresh profile to update weak topics
        apiGet<import("../types/baseline").StudentProfile>("/profiles/me").then((p) => dispatch({ type: "SET_PROFILE", payload: p })).catch(() => {});
      }).catch(() => {});
    }
    return (
      <div className="practice-page">
        <div className="practice-summary">
          <h2>练习完成</h2>
          <div className="practice-summary-stats">
            <div className="practice-stat">
              <span className="practice-stat-value">{answers.length}</span>
              <span className="practice-stat-label">总题数</span>
            </div>
            <div className="practice-stat">
              <span className="practice-stat-value">{correctCount}</span>
              <span className="practice-stat-label">正确</span>
            </div>
            <div className="practice-stat">
              <span className="practice-stat-value">{answers.length - correctCount}</span>
              <span className="practice-stat-label">错误</span>
            </div>
            <div className="practice-stat">
              <span className="practice-stat-value">{avgScore}%</span>
              <span className="practice-stat-label">平均分</span>
            </div>
          </div>
          <div className="practice-summary-detail">
            {answers.map((a, i) => (
              <div key={i} className={`practice-result-item ${a.correct ? "correct" : "wrong"}`}>
                <span>第 {i + 1} 题</span>
                <span>{a.correct ? "✓ 正确" : "✗ 错误"}</span>
                <span>{a.score}分</span>
              </div>
            ))}
          </div>
          <button type="button" className="practice-btn-restart" onClick={handleRestart}>重新练习</button>
          <button type="button" className="practice-btn-next" onClick={() => navigate("/map")} style={{ marginLeft: 8 }}>查看学习路径</button>
        </div>
      </div>
    );
  }

  return (
    <div className="practice-page">
      <div className="practice-header">
        <h2>📝 练习模式</h2>
        <div className="practice-filters">
          <select value={filterType} onChange={(e) => setFilterType(e.target.value)}>
            <option value="">全部题型</option>
            <option value="choice">选择题</option>
            <option value="blank">填空题</option>
            <option value="short_answer">简答题</option>
            <option value="programming">编程题</option>
          </select>
          <select value={filterDifficulty} onChange={(e) => setFilterDifficulty(e.target.value)}>
            <option value="">全部难度</option>
            <option value="easy">简单</option>
            <option value="medium">中等</option>
            <option value="hard">困难</option>
          </select>
          <input
            placeholder="知识点筛选"
            value={filterKP}
            onChange={(e) => setFilterKP(e.target.value)}
            className="practice-filter-kp"
          />
          <button type="button" className="practice-btn-next" onClick={() => setTab("manage")}>题库管理</button>
          <button type="button" className="practice-btn-next" onClick={() => setTab("review")}>复习计划</button>
        </div>
      </div>

      {restoreNotice && (
        <div className="res-lib-card-meta" style={{ marginBottom: 10, display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
          <span style={{ color: "#2563eb" }}>{restoreNotice}</span>
          <button
            type="button"
            className="res-lib-delete"
            style={{ color: "#9ca3af" }}
            onClick={handleRestart}
          >
            重新开始
          </button>
        </div>
      )}

      <div className="practice-progress">
        <div className="practice-progress-bar">
          <div className="practice-progress-fill" style={{ width: `${((currentIdx + 1) / questions.length) * 100}%` }} />
        </div>
        <span>{currentIdx + 1} / {questions.length}</span>
        <span className="practice-correct-rate">
          正确率 {answers.length > 0 ? Math.round((answers.filter((a) => a.correct).length / answers.length) * 100) : 0}%
        </span>
      </div>

      <div className="practice-question">
        <div className="practice-question-meta">
          <span className="practice-type">{TYPE_LABELS[currentQuestion.question_type] ?? currentQuestion.question_type}</span>
          {currentQuestion.difficulty_level && <span className="practice-diff">{currentQuestion.difficulty_level}</span>}
          {currentQuestion.knowledge_point && <span className="practice-kp">{currentQuestion.knowledge_point}</span>}
        </div>
        <div className="practice-stem">{currentQuestion.stem}</div>

        {currentQuestion.question_type === "choice" && currentQuestion.options ? (
          <div className="practice-options">
            {currentQuestion.options.map((opt, i) => {
              const letter = String.fromCharCode(65 + i);
              return (
                <button
                  key={i}
                  type="button"
                  className={`practice-option ${selectedOption === letter || selectedOption === opt ? "selected" : ""} ${
                    gradeResult ? (opt === currentQuestion.answer || letter === currentQuestion.answer ? "correct-answer" : "") : ""
                  }`}
                  onClick={() => !gradeResult && (setSelectedOption(letter), setGradeResult(null))}
                  disabled={!!gradeResult}
                >
                  <span className="practice-option-letter">{letter}</span>
                  <span>{opt}</span>
                </button>
              );
            })}
          </div>
        ) : (
          <textarea
            className="practice-input"
            value={userAnswer}
            onChange={(e) => setUserAnswer(e.target.value)}
            placeholder="输入你的答案..."
            disabled={!!gradeResult}
            rows={4}
          />
        )}

        {!gradeResult ? (
          <button
            type="button"
            className="practice-btn-submit"
            onClick={handleSubmit}
            disabled={grading || (!userAnswer.trim() && !selectedOption)}
          >
            {grading ? "评分中..." : "提交答案"}
          </button>
        ) : (
          <div className="practice-feedback">
            <div className={`practice-score ${gradeResult.is_correct ? "correct" : "wrong"}`}>
              {gradeResult._grading_method === "fallback" ? `${gradeResult.score}参考分` : `${gradeResult.score}分`}
            </div>
            <div className="practice-feedback-text">{gradeResult.feedback}</div>
            {gradeResult.key_points_hit && gradeResult.key_points_hit.length > 0 && (
              <div className="practice-points">
                <span className="practice-points-label">✓ 答对要点：</span>
                {gradeResult.key_points_hit.map((p, i) => <span key={i} className="practice-point hit">{p}</span>)}
              </div>
            )}
            {gradeResult.key_points_missed && gradeResult.key_points_missed.length > 0 && (
              <div className="practice-points">
                <span className="practice-points-label">✗ 遗漏要点：</span>
                {gradeResult.key_points_missed.map((p, i) => <span key={i} className="practice-point missed">{p}</span>)}
              </div>
            )}
            {currentQuestion.explanation && (
              <details className="practice-explanation">
                <summary>查看解析</summary>
                <p>{currentQuestion.explanation}</p>
              </details>
            )}
            <button type="button" className="practice-btn-next" onClick={handleNext}>
              {currentIdx + 1 >= questions.length ? "查看结果" : "下一题 →"}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
