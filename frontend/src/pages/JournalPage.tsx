import { useCallback, useEffect, useState } from "react";
import { apiGet, getFriendlyError } from "../api/client";
import { Spinner } from "../components/common/Spinner";

interface JournalItem {
  type: string;
  title: string;
  detail: string;
  at: string;
}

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

const TYPE_COLORS: Record<string, string> = { 练习: "#059669", 答题: "#2563eb", 资源: "#7c3aed" };

export function JournalPage() {
  const [items, setItems] = useState<JournalItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setItems(await apiGet<JournalItem[]>("/journal?limit=80"));
    } catch (e) {
      setError(e instanceof Error ? getFriendlyError(e.message) : "加载学习日志失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  return (
    <div className="page-container journal-page">
      <div className="page-header" style={{ marginBottom: 16 }}>
        <div>
          <h1 style={{ margin: 0, fontSize: 22 }}>📔 学习日志</h1>
          <p className="res-lib-card-meta">自动记录你的练习、答题与资源操作，按时间倒序排列。</p>
        </div>
        <div style={{ display: "flex", gap: 8 }}>
          <button className="dashboard-btn" type="button" onClick={() => downloadWithAuth("/api/v1/journal/export", "autolearning_journal.md")}>
            导出 Markdown
          </button>
          <button className="dashboard-btn" type="button" onClick={() => downloadWithAuth("/api/v1/reviews/export-anki", "autolearning_anki_cards.txt")}>
            导出复习卡片 (Anki)
          </button>
        </div>
      </div>

      {error && <div className="page-error" style={{ marginBottom: 10 }}>{error}</div>}
      {loading ? (
        <div className="page-center"><Spinner /></div>
      ) : items.length === 0 ? (
        <p className="res-lib-empty">暂无学习日志，去练习或整理资源吧。</p>
      ) : (
        <div className="dashboard-card">
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            {items.map((it, i) => (
              <div key={i} style={{ display: "flex", gap: 10, alignItems: "flex-start", borderBottom: "1px solid var(--border-primary)", paddingBottom: 8 }}>
                <span className="res-lib-type" style={{ color: TYPE_COLORS[it.type] || "#9ca3af", flexShrink: 0 }}>{it.type}</span>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontSize: 14 }}>{it.title}{it.detail ? ` — ${it.detail}` : ""}</div>
                  <div className="res-lib-card-meta">{it.at ? new Date(it.at).toLocaleString() : ""}</div>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
