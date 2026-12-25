import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { Spinner } from "../components/common/Spinner";

interface SharedResource {
  title: string;
  resource_type: string;
  knowledge_point: string;
  difficulty: string;
  content: string;
  tags: string[];
  created_at: string | null;
}

export function SharedResourcePage() {
  const { token } = useParams<{ token: string }>();
  const [data, setData] = useState<SharedResource | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!token) {
      setError("链接无效");
      setLoading(false);
      return;
    }
    fetch(`/api/v1/resources/shared/${encodeURIComponent(token)}`)
      .then(async (res) => {
        const body = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(body?.detail || "资源不存在或分享已取消");
        return body.data as SharedResource;
      })
      .then((d) => setData(d))
      .catch((e) => setError(e instanceof Error ? e.message : "加载失败"))
      .finally(() => setLoading(false));
  }, [token]);

  return (
    <main style={{ maxWidth: 900, margin: "0 auto", padding: "32px 20px", fontFamily: "inherit" }}>
      {loading && <div style={{ textAlign: "center", padding: 40 }}><Spinner /></div>}
      {error && (
        <div style={{ textAlign: "center", padding: 40, color: "var(--status-error)" }}>
          <h2>无法打开分享资源</h2>
          <p>{error}</p>
        </div>
      )}
      {data && (
        <article style={{ border: "1px solid var(--border-primary)", borderRadius: 12, padding: 24, background: "var(--bg-card)" }}>
          <div style={{ fontSize: 12, color: "var(--text-tertiary)", marginBottom: 6 }}>
            AutoLearning · 只读分享
          </div>
          <h1 style={{ margin: "0 0 8px", fontSize: 22 }}>{data.title}</h1>
          <div style={{ fontSize: 12, color: "var(--text-tertiary)", marginBottom: 16 }}>
            知识点：{data.knowledge_point} · 类型：{data.resource_type} · 难度：{data.difficulty}
            {data.created_at ? ` · ${new Date(data.created_at).toLocaleDateString()}` : ""}
            {data.tags.length > 0 ? ` · ${data.tags.map((t) => `#${t}`).join(" ")}` : ""}
          </div>
          <pre style={{ whiteSpace: "pre-wrap", lineHeight: 1.7, fontSize: 14, fontFamily: "inherit", margin: 0 }}>{data.content}</pre>
        </article>
      )}
      <div style={{ textAlign: "center", marginTop: 20, fontSize: 12 }}>
        <a href="/" style={{ color: "var(--accent-primary)" }}>打开 AutoLearning 学习平台</a>
      </div>
    </main>
  );
}
