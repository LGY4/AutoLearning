import { useCallback, useEffect, useMemo, useState } from "react";
import { apiGet, apiPost, apiPatch, apiDelete, getFriendlyError } from "../api/client";
import { Spinner } from "../components/common/Spinner";

interface TaskItem {
  task_id: string;
  title: string;
  note: string;
  knowledge_point: string;
  due_date: string;
  status: string;
  created_at?: string;
}

interface CalendarEvent {
  date: string;
  type: string;
  title: string;
  status?: string;
}

const STATUS_COLUMNS = [
  { key: "todo", label: "待办" },
  { key: "doing", label: "进行中" },
  { key: "done", label: "已完成" },
];

function downloadWithAuth(url: string, filename: string) {
  fetch(url, { headers: { Authorization: `Bearer ${localStorage.getItem("autolearning_access_token") || ""}` } })
    .then((res) => {
      if (!res.ok) throw new Error("导出失败");
      return res.blob();
    })
    .then((blob) => {
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(a.href);
    })
    .catch(() => { /* ignore */ });
}

export function PlanPage() {
  const now = new Date();
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [dueDate, setDueDate] = useState("");
  const [kp, setKp] = useState("");
  const [month, setMonth] = useState(`${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`);
  const [events, setEvents] = useState<CalendarEvent[]>([]);

  const loadTasks = useCallback(async () => {
    try {
      const data = await apiGet<{ tasks: TaskItem[] }>("/tasks");
      setTasks(data.tasks || []);
    } catch (e) {
      setError(e instanceof Error ? getFriendlyError(e.message) : "加载任务失败");
    } finally {
      setLoading(false);
    }
  }, []);

  const loadCalendar = useCallback(async (m: string) => {
    try {
      const data = await apiGet<{ events: CalendarEvent[] }>(`/tasks/calendar?month=${encodeURIComponent(m)}`);
      setEvents(data.events || []);
    } catch { /* ignore */ }
  }, []);

  useEffect(() => { void loadTasks(); }, [loadTasks]);
  useEffect(() => { void loadCalendar(month); }, [month, loadCalendar]);

  const addTask = async () => {
    if (!title.trim()) return;
    try {
      await apiPost("/tasks", { title: title.trim(), knowledge_point: kp.trim(), due_date: dueDate });
      setTitle("");
      setKp("");
      setDueDate("");
      await loadTasks();
      await loadCalendar(month);
    } catch (e) {
      setError(e instanceof Error ? getFriendlyError(e.message) : "创建任务失败");
    }
  };

  const moveTask = async (task: TaskItem, status: string) => {
    try {
      await apiPatch(`/tasks/${task.task_id}`, { status });
      setTasks((prev) => prev.map((t) => (t.task_id === task.task_id ? { ...t, status } : t)));
    } catch (e) {
      setError(e instanceof Error ? getFriendlyError(e.message) : "更新失败");
    }
  };

  const removeTask = async (task: TaskItem) => {
    try {
      await apiDelete(`/tasks/${task.task_id}`);
      setTasks((prev) => prev.filter((t) => t.task_id !== task.task_id));
    } catch (e) {
      setError(e instanceof Error ? getFriendlyError(e.message) : "删除失败");
    }
  };

  const groupedEvents = useMemo(() => {
    const map: Record<string, CalendarEvent[]> = {};
    for (const ev of events) {
      const d = ev.date || "未定日期";
      (map[d] = map[d] || []).push(ev);
    }
    return Object.entries(map).sort((a, b) => a[0].localeCompare(b[0]));
  }, [events]);

  return (
    <div className="page-container plan-page">
      <div className="page-header" style={{ marginBottom: 16 }}>
        <div>
          <h1 style={{ margin: 0, fontSize: 22 }}>🗓️ 学习计划</h1>
          <p className="res-lib-card-meta">把学习任务和复习日期放在一起，到期提醒一目了然。</p>
        </div>
        <button
          className="dashboard-btn"
          type="button"
          onClick={() => downloadWithAuth("/api/v1/tasks/calendar.ics", "autolearning_calendar.ics")}
        >
          导出日历 (.ics)
        </button>
      </div>

      {error && <div className="page-error" style={{ marginBottom: 10 }}>{error}</div>}

      <div className="dashboard-card" style={{ marginBottom: 16 }}>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <input className="res-lib-search" style={{ flex: "2 1 220px" }} placeholder="要做什么？例如：复习二叉树遍历" value={title} onChange={(e) => setTitle(e.target.value)} onKeyDown={(e) => e.key === "Enter" && void addTask()} />
          <input className="res-lib-search" style={{ flex: "1 1 120px" }} placeholder="关联知识点（可选）" value={kp} onChange={(e) => setKp(e.target.value)} />
          <input type="date" value={dueDate} onChange={(e) => setDueDate(e.target.value)} />
          <button className="res-lib-upload-submit" type="button" onClick={() => void addTask()} disabled={!title.trim()}>添加任务</button>
        </div>
      </div>

      {loading ? (
        <div className="page-center"><Spinner /></div>
      ) : (
        <div className="task-board" style={{ display: "grid", gridTemplateColumns: "repeat(3, minmax(0, 1fr))", gap: 12, marginBottom: 20 }}>
          {STATUS_COLUMNS.map((col) => (
            <div key={col.key} className="dashboard-card" style={{ minHeight: 160 }}>
              <h3 style={{ marginTop: 0 }}>{col.label}（{tasks.filter((t) => t.status === col.key).length}）</h3>
              <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                {tasks.filter((t) => t.status === col.key).map((task) => (
                  <div key={task.task_id} style={{ border: "1px solid var(--border-primary)", borderRadius: 8, padding: 10 }}>
                    <div style={{ fontWeight: 600, fontSize: 14 }}>{task.title}</div>
                    <div className="res-lib-card-meta" style={{ marginTop: 4 }}>
                      {task.knowledge_point ? `${task.knowledge_point} · ` : ""}
                      {task.due_date ? `截止 ${task.due_date}` : "无截止日期"}
                    </div>
                    <div style={{ display: "flex", gap: 6, marginTop: 6, flexWrap: "wrap" }}>
                      {task.status !== "todo" && <button className="res-lib-delete" style={{ color: "#9ca3af" }} onClick={() => void moveTask(task, "todo")} type="button">回到待办</button>}
                      {task.status !== "doing" && <button className="res-lib-delete" style={{ color: "#2563eb" }} onClick={() => void moveTask(task, "doing")} type="button">开始</button>}
                      {task.status !== "done" && <button className="res-lib-delete" style={{ color: "#16a34a" }} onClick={() => void moveTask(task, "done")} type="button">完成</button>}
                      <button className="res-lib-delete" onClick={() => void removeTask(task)} type="button">删除</button>
                    </div>
                  </div>
                ))}
                {tasks.filter((t) => t.status === col.key).length === 0 && (
                  <p className="res-lib-empty" style={{ fontSize: 12 }}>暂无</p>
                )}
              </div>
            </div>
          ))}
        </div>
      )}

      <div className="dashboard-card">
        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap", marginBottom: 10 }}>
          <h3 style={{ margin: 0 }}>📅 任务与复习日历</h3>
          <input type="month" value={month} onChange={(e) => setMonth(e.target.value)} />
          <span className="res-lib-card-meta">本月 {events.length} 个安排</span>
        </div>
        {groupedEvents.length === 0 ? (
          <p className="res-lib-empty">本月暂无任务或复习安排。</p>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            {groupedEvents.map(([date, list]) => (
              <div key={date} style={{ display: "flex", gap: 10, alignItems: "flex-start", borderBottom: "1px solid var(--border-primary)", paddingBottom: 8 }}>
                <div style={{ minWidth: 92, fontWeight: 600, fontSize: 13 }}>{date}</div>
                <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                  {list.map((ev, i) => (
                    <div key={i} style={{ fontSize: 13 }}>
                      <span className="res-lib-type" style={{ marginRight: 6 }}>{ev.type === "task" ? "任务" : "复习"}</span>
                      {ev.title}
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
