import { useCallback, useEffect, useState } from "react";
import { apiGet, getFriendlyError } from "../api/client";
import { Spinner } from "../components/common/Spinner";

interface Readiness {
  status: string;
  critical_failures: number;
  warnings: number;
  checks: Array<{ name: string; ok: boolean; critical: boolean; detail: string }>;
}

interface SettingsData {
  model: { provider: string; model: string; api_base: string; key_configured: boolean; cache_ttl_seconds: number; cache_max_entries: number };
  embedding: { provider: string; model: string; status: Record<string, unknown> };
  storage: { repository_backend: string; rag_backend: string; chroma_dir: string };
}

interface IndexMeta {
  active: string;
  version: number | null;
  built_at: string | null;
  chunk_count: number | null;
  embedding_model: string | null;
  history: Array<{ version: number; collection: string; built_at: string; chunk_count: number }>;
}

const STATUS_LABELS: Record<string, string> = { ready: "全部就绪", degraded: "可用（部分能力降级）", blocked: "存在阻塞项" };

export function SettingsPage() {
  const [settingsData, setSettingsData] = useState<SettingsData | null>(null);
  const [readiness, setReadiness] = useState<Readiness | null>(null);
  const [alerts, setAlerts] = useState<Array<{ level: string; message: string }>>([]);
  const [indexMeta, setIndexMeta] = useState<IndexMeta | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [s, r, a, idx] = await Promise.all([
        apiGet<SettingsData>("/system/settings"),
        apiGet<Readiness>("/system/readiness"),
        apiGet<{ alerts: Array<{ level: string; message: string }> }>("/system/alerts").catch(() => ({ alerts: [] })),
        apiGet<IndexMeta>("/knowledge/index/versions").catch(() => null),
      ]);
      setSettingsData(s);
      setReadiness(r);
      setAlerts(a.alerts || []);
      setIndexMeta(idx);
    } catch (e) {
      setError(e instanceof Error ? getFriendlyError(e.message) : "加载设置失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  if (loading) return <div className="page-center"><Spinner /></div>;

  return (
    <div className="page-container settings-page">
      <div className="page-header" style={{ marginBottom: 16 }}>
        <div>
          <h1 style={{ margin: 0, fontSize: 22 }}>⚙️ 设置与就绪检查</h1>
          <p className="res-lib-card-meta">集中查看模型、知识库、存储与各项能力状态；修改密钥请编辑 backend/.env。</p>
        </div>
        <button className="dashboard-btn" type="button" onClick={() => void load()}>重新检查</button>
      </div>

      {error && <div className="page-error" style={{ marginBottom: 10 }}>{error}</div>}

      {readiness && (
        <div className="dashboard-card" style={{ marginBottom: 16 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 10, flexWrap: "wrap" }}>
            <h3 style={{ margin: 0 }}>系统就绪检查</h3>
            <span className="res-lib-type" style={{ color: readiness.status === "ready" ? "#16a34a" : readiness.status === "blocked" ? "#ef4444" : "#d97706" }}>
              {STATUS_LABELS[readiness.status] || readiness.status}
            </span>
            <span className="res-lib-card-meta">阻塞 {readiness.critical_failures} · 建议 {readiness.warnings}</span>
          </div>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: 8 }}>
            {readiness.checks.map((c) => (
              <div key={c.name} style={{ display: "flex", gap: 8, alignItems: "flex-start", border: "1px solid var(--border-primary)", borderRadius: 8, padding: 8 }}>
                <span style={{ color: c.ok ? "#16a34a" : c.critical ? "#ef4444" : "#d97706", fontWeight: 700 }}>{c.ok ? "✓" : c.critical ? "✕" : "!"}</span>
                <div style={{ minWidth: 0 }}>
                  <div style={{ fontSize: 13, fontWeight: 600 }}>{c.name}</div>
                  <div className="res-lib-card-meta" style={{ wordBreak: "break-word" }}>{c.detail}</div>
                </div>
              </div>
            ))}
          </div>
          {alerts.length > 0 && (
            <div style={{ marginTop: 10 }}>
              {alerts.map((a, i) => (
                <div key={i} className="res-lib-card-meta" style={{ color: "#d97706" }}>⚠ {a.message}</div>
              ))}
            </div>
          )}
        </div>
      )}

      {settingsData && (
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: 16 }}>
          <div className="dashboard-card">
            <h3 style={{ marginTop: 0 }}>大模型</h3>
            <div className="dashboard-pref-grid">
              <div><span>服务提供方</span><strong>{settingsData.model.provider}</strong></div>
              <div><span>模型</span><strong>{settingsData.model.model || "—"}</strong></div>
              <div><span>API 地址</span><strong>{settingsData.model.api_base || "—"}</strong></div>
              <div><span>密钥配置</span><strong>{settingsData.model.key_configured ? "已配置" : "未配置"}</strong></div>
              <div><span>响应缓存有效期</span><strong>{settingsData.model.cache_ttl_seconds} 秒</strong></div>
              <div><span>缓存容量</span><strong>{settingsData.model.cache_max_entries} 条</strong></div>
            </div>
          </div>
          <div className="dashboard-card">
            <h3 style={{ marginTop: 0 }}>向量嵌入</h3>
            <div className="dashboard-pref-grid">
              <div><span>提供方</span><strong>{settingsData.embedding.provider}</strong></div>
              <div><span>模型</span><strong>{settingsData.embedding.model}</strong></div>
              <div><span>当前模式</span><strong>{String(settingsData.embedding.status?.active_mode || "未调用")}</strong></div>
              <div><span>维度</span><strong>{String(settingsData.embedding.status?.dimension ?? "—")}</strong></div>
            </div>
          </div>
          <div className="dashboard-card">
            <h3 style={{ marginTop: 0 }}>存储</h3>
            <div className="dashboard-pref-grid">
              <div><span>业务数据</span><strong>{settingsData.storage.repository_backend}</strong></div>
              <div><span>检索后端</span><strong>{settingsData.storage.rag_backend}</strong></div>
              <div><span>向量目录</span><strong style={{ wordBreak: "break-all" }}>{settingsData.storage.chroma_dir}</strong></div>
            </div>
          </div>
          {indexMeta && (
            <div className="dashboard-card">
              <h3 style={{ marginTop: 0 }}>知识索引版本</h3>
              <div className="dashboard-pref-grid">
                <div><span>当前版本</span><strong>v{indexMeta.version ?? "—"}</strong></div>
                <div><span>当前集合</span><strong style={{ wordBreak: "break-all" }}>{indexMeta.active}</strong></div>
                <div><span>片段数</span><strong>{indexMeta.chunk_count ?? "—"}</strong></div>
                <div><span>构建时间</span><strong>{indexMeta.built_at ? new Date(indexMeta.built_at).toLocaleString() : "—"}</strong></div>
              </div>
              {indexMeta.history && indexMeta.history.length > 0 && (
                <div className="res-lib-card-meta" style={{ marginTop: 8 }}>
                  历史版本：{indexMeta.history.map((h) => `v${h.version}(${h.chunk_count})`).join(" · ")}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
