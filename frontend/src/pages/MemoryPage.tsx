import { useCallback, useEffect, useState } from "react";
import { apiGet, apiPatch, getFriendlyError } from "../api/client";
import { Spinner } from "../components/common/Spinner";

interface MemoryL2 {
  knowledge_point: string;
  dimensions: { mastery: string; application: string; memory: string; understanding: string };
  mastery_score: number;
  weak: boolean;
  evidence: { practice_count: number; avg_score: number | null; last_at: string | null };
  note: string;
  pinned: boolean;
}

interface MemoryData {
  l3: {
    summary: string;
    learning_style: string;
    target_course: string;
    current_goal: string;
    overall_level: string;
    weak_topics: string[];
    known_topics: string[];
  };
  l2: MemoryL2[];
  l1: Array<{ type: string; title: string; detail: string; at: string }>;
  forgotten_count: number;
}

const DIM_LABELS: Record<string, string> = { mastery: "掌握", application: "应用", memory: "记忆", understanding: "理解" };
const DIM_VALUE: Record<string, number> = { low: 1, mid: 2, high: 3 };
const TYPE_LABELS: Record<string, string> = {
  exercise_grade: "练习评分", adaptive_quiz: "自适应测验", conversation_behavior: "对话行为",
  wrong_points: "错题记录", resource_consumption: "资源学习", path_node_complete: "路径完成", diagnostic_quiz: "入学诊断",
};

export function MemoryPage() {
  const [data, setData] = useState<MemoryData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<{ kp: string; note: string } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setData(await apiGet<MemoryData>("/memory"));
    } catch (e) {
      setError(e instanceof Error ? getFriendlyError(e.message) : "加载学习记忆失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const saveNote = async () => {
    if (!editing) return;
    try {
      await apiPatch("/memory", { knowledge_point: editing.kp, note: editing.note });
      setEditing(null);
      setNotice("学习记忆已更新");
      await load();
    } catch (e) {
      setError(e instanceof Error ? getFriendlyError(e.message) : "保存失败");
    }
  };

  const toggleHide = async (kp: string, hidden: boolean) => {
    try {
      await apiPatch("/memory", { knowledge_point: kp, hidden });
      setNotice(hidden ? `已忘记「${kp}」` : `已恢复「${kp}」`);
      await load();
    } catch (e) {
      setError(e instanceof Error ? getFriendlyError(e.message) : "操作失败");
    }
  };

  if (loading) return <div className="page-center"><Spinner /></div>;

  return (
    <div className="page-container memory-page">
      <div className="page-header" style={{ marginBottom: 16 }}>
        <div>
          <h1 style={{ margin: 0, fontSize: 22 }}>🧠 学习记忆</h1>
          <p className="res-lib-card-meta">系统对你的理解完全透明：可查看证据、添加备注、纠正或忘记。</p>
        </div>
        <button className="dashboard-btn" onClick={() => void load()} type="button">刷新</button>
      </div>

      {error && <div className="page-error" style={{ marginBottom: 10 }}>{error}</div>}
      {notice && <div className="res-lib-card-meta" style={{ marginBottom: 10, color: "#16a34a" }}>{notice}</div>}

      {data && (
        <>
          {/* L3 summary */}
          <div className="dashboard-card" style={{ marginBottom: 16 }}>
            <h3 style={{ marginTop: 0 }}>总体画像（综合）</h3>
            <div className="dashboard-pref-grid">
              <div><span>目标课程</span><strong>{data.l3.target_course || "—"}</strong></div>
              <div><span>当前目标</span><strong>{data.l3.current_goal || "—"}</strong></div>
              <div><span>学习风格</span><strong>{data.l3.learning_style || "mixed"}</strong></div>
              <div><span>整体水平</span><strong>{data.l3.overall_level || "beginner"}</strong></div>
            </div>
            <div style={{ marginTop: 8, fontSize: 13, color: "var(--text-tertiary)" }}>{data.l3.summary}</div>
            {data.l3.weak_topics.length > 0 && (
              <div style={{ marginTop: 10 }}>
                <span className="res-lib-card-meta">薄弱知识点：</span>
                {data.l3.weak_topics.map((kp) => (
                  <button key={kp} type="button" className="res-lib-chip" style={{ color: "#d97706" }} onClick={() => toggleHide(kp, true)} title="点击可忘记该知识点">
                    {kp}
                  </button>
                ))}
              </div>
            )}
          </div>

          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))", gap: 16 }}>
            {/* L2 facts */}
            <div className="dashboard-card">
              <h3 style={{ marginTop: 0 }}>知识点记忆（事实）</h3>
              {data.l2.length === 0 ? (
                <p className="res-lib-empty">暂无知识点记忆，完成练习或对话后会在这里出现。</p>
              ) : (
                <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                  {data.l2.map((item) => (
                    <div key={item.knowledge_point} style={{ border: "1px solid var(--border-primary)", borderRadius: 8, padding: 10 }}>
                      <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                        <strong style={{ fontSize: 14 }}>{item.knowledge_point}</strong>
                        {item.weak && <span className="res-lib-type" style={{ color: "#d97706" }}>薄弱</span>}
                        {item.pinned && <span className="res-lib-type" style={{ color: "#2563eb" }}>已置顶</span>}
                        <span className="res-lib-card-meta" style={{ marginLeft: "auto" }}>掌握度 {Math.round(item.mastery_score * 100)}%</span>
                      </div>
                      <div style={{ display: "flex", gap: 8, marginTop: 6, flexWrap: "wrap", fontSize: 12 }}>
                        {Object.entries(item.dimensions).map(([k, v]) => (
                          <span key={k} style={{ padding: "1px 8px", borderRadius: 10, background: "var(--bg-card)", color: "var(--text-tertiary)" }}>
                            {DIM_LABELS[k] || k} {"●".repeat(DIM_VALUE[v] || 1)}
                          </span>
                        ))}
                      </div>
                      <div className="res-lib-card-meta" style={{ marginTop: 6 }}>
                        证据：练习 {item.evidence.practice_count} 次
                        {item.evidence.avg_score != null ? ` · 平均 ${item.evidence.avg_score} 分` : ""}
                        {item.evidence.last_at ? ` · 最近 ${new Date(item.evidence.last_at).toLocaleString()}` : ""}
                      </div>
                      {editing?.kp === item.knowledge_point ? (
                        <div style={{ marginTop: 8 }}>
                          <textarea rows={2} style={{ width: "100%" }} value={editing.note} onChange={(e) => setEditing({ ...editing, note: e.target.value })} placeholder="添加你的备注（系统会在回答时参考）" />
                          <button className="res-lib-delete" style={{ color: "#16a34a" }} onClick={() => void saveNote()} type="button">保存备注</button>
                          <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => setEditing(null)} type="button">取消</button>
                        </div>
                      ) : (
                        <>
                          {item.note && <div style={{ marginTop: 6, fontSize: 12, color: "#93c5fd" }}>备注：{item.note}</div>}
                          <div style={{ display: "flex", gap: 8, marginTop: 6 }}>
                            <button className="res-lib-delete" style={{ color: "#2563eb" }} onClick={() => setEditing({ kp: item.knowledge_point, note: item.note })} type="button">编辑备注</button>
                            <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => void toggleHide(item.knowledge_point, true)} type="button">忘记</button>
                          </div>
                        </>
                      )}
                    </div>
                  ))}
                </div>
              )}
              {data.forgotten_count > 0 && (
                <div className="res-lib-card-meta" style={{ marginTop: 10 }}>
                  已忘记 {data.forgotten_count} 个知识点（不再出现在个性化推荐中）。
                </div>
              )}
            </div>

            {/* L1 trace */}
            <div className="dashboard-card">
              <h3 style={{ marginTop: 0 }}>近期学习轨迹（原始记录）</h3>
              {data.l1.length === 0 ? (
                <p className="res-lib-empty">暂无学习轨迹。</p>
              ) : (
                <div style={{ display: "flex", flexDirection: "column", gap: 8, maxHeight: 420, overflowY: "auto" }}>
                  {data.l1.map((ev, i) => (
                    <div key={i} style={{ borderLeft: "3px solid #2563eb", paddingLeft: 8 }}>
                      <div className="res-lib-card-meta">{ev.at ? new Date(ev.at).toLocaleString() : ""} · {TYPE_LABELS[ev.type] || ev.type}</div>
                      <div style={{ fontSize: 13 }}>{ev.title}{ev.detail ? ` — ${ev.detail}` : ""}</div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </>
      )}
    </div>
  );
}
