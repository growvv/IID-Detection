"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";

type Device = { id: string };

type RunMeta = {
  run_id: string;
  created_at?: string;
  updated_at?: string;
  ended_at?: string;
  status?: string;
  task?: string;
  device_id?: string | null;
  model?: string;
  base_url?: string;
  steps?: number;
  message?: string;
};

type RunsResponse = {
  runs: RunMeta[];
  page: number;
  limit: number;
  total: number;
  has_more: boolean;
  batch?: string | null;
};

function badgeStyle(status: string): React.CSSProperties {
  const bg =
    status === "PASS"
      ? "rgba(34,197,94,0.18)"
      : status === "FAIL"
        ? "rgba(239,68,68,0.18)"
        : status === "NEEDS_MANUAL"
          ? "rgba(234,179,8,0.18)"
          : "rgba(255,255,255,0.06)";
  const border =
    status === "PASS"
      ? "rgba(34,197,94,0.4)"
      : status === "FAIL"
        ? "rgba(239,68,68,0.4)"
        : status === "NEEDS_MANUAL"
          ? "rgba(234,179,8,0.4)"
          : "rgba(255,255,255,0.18)";
  return {
    fontSize: 12,
    padding: "2px 8px",
    borderRadius: 999,
    background: bg,
    border: `1px solid ${border}`,
    color: "var(--text)",
    display: "inline-block",
    whiteSpace: "nowrap",
  };
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label style={{ display: "grid", gap: 6 }}>
      <span className="muted" style={{ fontSize: 12 }}>
        {label}
      </span>
      {children}
    </label>
  );
}

function parseIso(s: string) {
  const t = Date.parse(s);
  return Number.isFinite(t) ? t : null;
}

function fmtDurationMs(ms: number) {
  if (!Number.isFinite(ms) || ms < 0) return "—";
  const sec = Math.round(ms / 1000);
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = sec % 60;
  if (h > 0) return `${h}h ${m}m ${s}s`;
  if (m > 0) return `${m}m ${s}s`;
  return `${s}s`;
}

function runDurationLabel(r: RunMeta) {
  const created = r.created_at ? parseIso(String(r.created_at)) : null;
  if (created === null) return "—";
  const status = String(r.status ?? "");
  if (status === "RUNNING") return fmtDurationMs(Date.now() - created);
  const ended = r.ended_at ? parseIso(String(r.ended_at)) : null;
  const updated = r.updated_at ? parseIso(String(r.updated_at)) : null;
  const endTs = ended ?? updated;
  if (endTs === null) return "—";
  return fmtDurationMs(endTs - created);
}

export default function HomePage() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const [devices, setDevices] = useState<Device[]>([]);
  const [deviceId, setDeviceId] = useState<string>("");

  const [mode, setMode] = useState<"task" | "explore" | "monkey">(() => {
    if (typeof window === "undefined") return "task";
    try {
      const v = (localStorage.getItem("autoglm.home.start.mode") ?? "").trim();
      if (v === "explore" || v === "monkey" || v === "task") return v;
    } catch {}
    return "task";
  });
  const [seed, setSeed] = useState<number>(() => {
    if (typeof window === "undefined") return 0;
    try {
      const v = Number(localStorage.getItem("autoglm.home.start.seed") ?? "0");
      return Number.isFinite(v) ? Math.max(0, Math.floor(v)) : 0;
    } catch {
      return 0;
    }
  });
  const [task, setTask] = useState<string>("打开美团，停留在首页，关闭弹窗。只做浏览，不登录不下单不支付。");
  const [baseUrl, setBaseUrl] = useState<string>("http://211.71.15.50:8100/v1/");
  const [model, setModel] = useState<string>("autoglm-phone-9b");
  const [apiKey, setApiKey] = useState<string>("");
  const [maxSteps, setMaxSteps] = useState<number>(20);
  const [delayS, setDelayS] = useState<number>(0);
  const [startImageSizeAnalyze, setStartImageSizeAnalyze] = useState<boolean>(() => {
    if (typeof window === "undefined") return true;
    try {
      const v = localStorage.getItem("autoglm.home.start.imageSizeAnalyze");
      if (v === null) return true;
      return v === "1";
    } catch {
      return true;
    }
  });

  const [runs, setRuns] = useState<RunMeta[]>([]);
  const [runsPage, setRunsPage] = useState(() => {
    const v = Number(searchParams.get("page") ?? "1");
    return Number.isFinite(v) && v > 0 ? Math.floor(v) : 1;
  });
  const runsLimit = 10;
  const [runsTotal, setRunsTotal] = useState(0);
  const [runsHasMore, setRunsHasMore] = useState(false);
  const [batchIds, setBatchIds] = useState<string[]>([]);
  const [batchFilter, setBatchFilter] = useState<string>(() => searchParams.get("batch") ?? "");
  const [searchQuery, setSearchQuery] = useState<string>(() => searchParams.get("q") ?? "");
  const [searchInput, setSearchInput] = useState<string>(() => searchParams.get("q") ?? "");
  const queryRef = useRef<{ page: number; batch: string; q: string }>({
    page: runsPage,
    batch: searchParams.get("batch") ?? "",
    q: searchParams.get("q") ?? "",
  });

  function syncListStateToUrl(next: { page: number; batch: string; q: string }) {
    const qs = new URLSearchParams();
    if (next.page > 1) qs.set("page", String(next.page));
    if (next.batch) qs.set("batch", next.batch);
    if (next.q.trim()) qs.set("q", next.q.trim());
    const suffix = qs.toString();
    router.replace(suffix ? `/?${suffix}` : "/");
  }

  function persistListState(next: { page: number; batch: string; q: string }) {
    try {
      localStorage.setItem("autoglm.home.listState", JSON.stringify(next));
    } catch {}
  }

  async function refreshDevices() {
    const res = await fetch("/api/devices", { cache: "no-store" });
    if (!res.ok) throw new Error(await res.text());
    const data = (await res.json()) as { devices: Device[] };
    setDevices(data.devices);
    if (data.devices.length) setDeviceId((prev) => prev || data.devices[0]!.id);
  }

  async function refreshRuns(page = runsPage, batch: string = batchFilter, q: string = searchQuery) {
    const qs = new URLSearchParams({ page: String(page), limit: String(runsLimit) });
    if (batch) qs.set("batch", batch);
    if (q.trim()) qs.set("q", q.trim());
    const res = await fetch(`/api/runs?${qs.toString()}`, { cache: "no-store" });
    if (!res.ok) throw new Error(await res.text());
    const data = (await res.json()) as RunsResponse;
    setRuns(data.runs);
    setRunsPage(data.page);
    setRunsTotal(data.total);
    setRunsHasMore(data.has_more);
    queryRef.current = { page: data.page, batch, q };
    syncListStateToUrl({ page: data.page, batch, q });
    persistListState({ page: data.page, batch, q });
  }

  async function refreshBatches() {
    const res = await fetch("/api/batches", { cache: "no-store" });
    if (!res.ok) throw new Error(await res.text());
    const data = (await res.json()) as { batches: string[] };
    if (Array.isArray(data.batches)) setBatchIds(data.batches);
  }

  useEffect(() => {
    refreshDevices().catch(() => {});
    refreshBatches().catch(() => {});
    // Restore list state from localStorage if URL doesn't specify it.
    try {
      const urlHasState = Boolean(searchParams.get("page") || searchParams.get("batch") || searchParams.get("q"));
      if (!urlHasState) {
        const raw = localStorage.getItem("autoglm.home.listState");
        if (raw) {
          const parsed = JSON.parse(raw) as any;
          const p = Number(parsed?.page ?? 1);
          const page = Number.isFinite(p) && p > 0 ? Math.floor(p) : 1;
          const batch = typeof parsed?.batch === "string" ? parsed.batch : "";
          const q = typeof parsed?.q === "string" ? parsed.q : "";
          setRunsPage(page);
          setBatchFilter(batch);
          setSearchQuery(q);
          setSearchInput(q);
          refreshRuns(page, batch, q).catch(() => {});
          return;
        }
      }
    } catch {}
    refreshRuns(runsPage, batchFilter, searchQuery).catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const onPageShow = (e: PageTransitionEvent) => {
      // When restoring from back/forward cache, refresh immediately (no need to wait for timer).
      if (!e.persisted) return;
      const cur = queryRef.current;
      refreshRuns(cur.page, cur.batch, cur.q).catch(() => {});
    };
    window.addEventListener("pageshow", onPageShow);
    return () => window.removeEventListener("pageshow", onPageShow);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const id = window.setInterval(() => {
      if (document.hidden) return;
      const cur = queryRef.current;
      refreshRuns(cur.page, cur.batch, cur.q).catch(() => {});
    }, 20000);
    return () => window.clearInterval(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function applySearch(next: string) {
    const q = next.trim();
    setSearchQuery(q);
    refreshRuns(1, batchFilter, q).catch(() => {});
  }

  useEffect(() => {
    const id = window.setInterval(() => {
      if (document.hidden) return;
      refreshDevices().catch(() => {});
    }, 60000);
    return () => window.clearInterval(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function startOnRunPage() {
    const q = new URLSearchParams();
    if (deviceId) q.set("deviceId", deviceId);
    q.set("mode", mode);
    if (seed > 0) q.set("seed", String(seed));
    if (mode !== "monkey" && task.trim()) q.set("task", task);
    q.set("baseUrl", baseUrl);
    q.set("model", model);
    if (apiKey.trim()) q.set("apiKey", apiKey.trim());
    q.set("maxSteps", String(maxSteps));
    q.set("delayS", String(delayS));
    q.set("imageSizeAnalyze", startImageSizeAnalyze ? "1" : "0");
    q.set("auto", "1");
    try {
      localStorage.setItem("autoglm.home.start.imageSizeAnalyze", startImageSizeAnalyze ? "1" : "0");
      localStorage.setItem("autoglm.home.start.mode", mode);
      localStorage.setItem("autoglm.home.start.seed", String(seed || 0));
    } catch {}
    router.push(`/runs/new?${q.toString()}`);
  }

  return (
    <main className="container">
      <header className="row">
        <div style={{ display: "grid", gap: 6 }}>
          <h1 style={{ margin: 0, fontSize: 22, fontWeight: 800 }}>AutoGLM Web UI</h1>
          <p className="muted" style={{ margin: 0, fontSize: 14 }}>
            设备选择 · 任务执行 · 逐步回放 · 历史记录
          </p>
        </div>
        <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
          <Link href="/analysis" className="btn" style={{ fontSize: 13, padding: "8px 12px" }}>
            AI 验收
          </Link>
        </div>
      </header>

      <section className="panel" style={{ marginTop: 18 }}>
        <div className="row">
          <h2 style={{ margin: 0, fontSize: 16 }}>启动任务</h2>
          <button className="btn btnPrimary" onClick={startOnRunPage} disabled={mode === "task" && !task.trim()}>
            开始执行
          </button>
        </div>

        <div style={{ marginTop: 12, display: "grid", gap: 12 }}>
          <div className="grid-3">
            <Field label="平台">
              <select className="input" value="Harmony (HDC)" disabled>
                <option value="Harmony (HDC)">Harmony (HDC)</option>
              </select>
            </Field>
            <Field label="设备">
              <select value={deviceId} onChange={(e) => setDeviceId(e.target.value)} className="input">
                {devices.length === 0 ? (
                  <option value="">（未发现设备）</option>
                ) : (
                  devices.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.id} (Connected)
                    </option>
                  ))
                )}
              </select>
            </Field>
            <Field label="模式">
              <select
                className="input"
                value={mode}
                onChange={(e) => setMode((e.target.value as any) ?? "task")}
              >
                <option value="task">任务（模型）</option>
                <option value="explore">通用探索（模型）</option>
                <option value="monkey">随机 Monkey（layout）</option>
              </select>
            </Field>
          </div>

          <div className="grid-3">
            <Field label="Base URL">
              <input value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} className="input" />
            </Field>
            <Field label="Model">
              <input value={model} onChange={(e) => setModel(e.target.value)} className="input" />
            </Field>
            <Field label="API Key（可选）">
              <input
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
                className="input"
                placeholder="（留空表示不使用）"
              />
            </Field>
          </div>

          <div className="grid-3">
            <Field label="Max Steps">
              <input
                type="number"
                min={1}
                max={100}
                value={maxSteps}
                onChange={(e) => setMaxSteps(Number(e.target.value))}
                className="input"
              />
            </Field>
            <Field label="Delay（秒）">
              <input
                type="number"
                min={0}
                step={0.1}
                value={delayS}
                onChange={(e) => setDelayS(Math.max(0, Number(e.target.value) || 0))}
                className="input"
              />
            </Field>
            <Field label="Seed（可选）">
              <input
                type="number"
                min={0}
                step={1}
                value={seed}
                onChange={(e) => setSeed(Math.max(0, Math.floor(Number(e.target.value) || 0)))}
                className="input"
                placeholder="0=随机"
              />
            </Field>
          </div>

          <label className="muted" style={{ display: "flex", gap: 8, alignItems: "center", fontSize: 12 }}>
            <input
              type="checkbox"
              checked={startImageSizeAnalyze}
              onChange={(e) => {
                const next = e.target.checked;
                setStartImageSizeAnalyze(next);
                try {
                  localStorage.setItem("autoglm.home.start.imageSizeAnalyze", next ? "1" : "0");
                } catch {}
              }}
            />
            开启大图小用检测（HDC / focus window）
          </label>

          <Field label="任务 / Prompt">
            <textarea
              value={task}
              onChange={(e) => setTask(e.target.value)}
              className="input"
              style={{ minHeight: 92, resize: "vertical" }}
              placeholder={
                mode === "explore"
                  ? "（留空使用通用探索 prompt）"
                  : mode === "monkey"
                    ? "（monkey 模式不需要任务）"
                    : "例如：打开美团搜索附近的火锅店"
              }
              disabled={mode === "monkey"}
            />
          </Field>
        </div>
      </section>

      <section className="panel" style={{ marginTop: 18 }}>
        <div className="row">
          <h2 style={{ margin: 0, fontSize: 16 }}>历史记录</h2>
          <span className="muted" style={{ fontSize: 12 }}>
            共 {runsTotal} 条 · 第 {runsPage} 页
          </span>
        </div>

        <div style={{ marginTop: 10, display: "grid", gap: 10 }}>
          <input
            className="input"
            placeholder="搜索（支持关键字或正则：/meituan|taobao/i）"
            value={searchInput}
            onChange={(e) => setSearchInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key !== "Enter") return;
              applySearch(searchInput);
            }}
            style={{ height: 40 }}
          />

          <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
            <button className="btn" onClick={() => applySearch(searchInput)} disabled={searchInput.trim() === searchQuery.trim()}>
              搜索
            </button>
            <button
              className="btn"
              onClick={() => {
                setSearchInput("");
                applySearch("");
              }}
              disabled={!searchQuery.trim() && !searchInput.trim()}
            >
              清空
            </button>
            <button
              className="btn"
              disabled={runsPage <= 1}
              onClick={() => refreshRuns(Math.max(1, runsPage - 1), batchFilter, searchQuery).catch(() => {})}
            >
              上一页
            </button>
            <button
              className="btn"
              disabled={!runsHasMore}
              onClick={() => refreshRuns(runsPage + 1, batchFilter, searchQuery).catch(() => {})}
            >
              下一页
            </button>
            <span className="muted" style={{ fontSize: 12 }}>
              每页 {runsLimit} 条
            </span>
            <label className="muted" style={{ display: "flex", gap: 8, alignItems: "center", fontSize: 12 }}>
              批次
              <select
                className="input"
                style={{ padding: "6px 10px", height: 34, minWidth: 200 }}
                value={batchFilter}
                onChange={(e) => {
                  const v = e.target.value;
                  setBatchFilter(v);
                  refreshRuns(1, v, searchQuery).catch(() => {});
                }}
              >
                <option value="">全部</option>
                {batchIds.map((b) => (
                  <option key={b} value={b}>
                    {b}
                  </option>
                ))}
              </select>
              {batchFilter ? (
                <button
                  className="btn"
                  onClick={() => {
                  setBatchFilter("");
                  refreshRuns(1, "", searchQuery).catch(() => {});
                }}
              >
                清除
              </button>
            ) : null}
            </label>
          </div>
        </div>

        <div className="scrollFrame" style={{ marginTop: 12 }}>
          <div className="scrollInner" style={{ maxHeight: "min(72vh, 760px)" }}>
            <table className="table tableCompact" style={{ tableLayout: "fixed" }}>
              <thead>
                <tr>
                  <th style={{ width: 90 }}>状态</th>
                  <th style={{ width: 170 }}>平台/设备</th>
                  <th style={{ width: 420 }}>任务</th>
                  <th style={{ width: 150 }}>时间</th>
                  <th style={{ width: 80 }}>时长</th>
                  <th style={{ width: 50 }}>步</th>
                  <th style={{ width: 70 }}>操作</th>
                </tr>
              </thead>
              <tbody>
                {runs.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="muted">
                      暂无历史记录（运行一次后会自动保存到 docs/deploy/web_runs/）。
                    </td>
                  </tr>
                ) : (
                  runs.map((r) => (
                    <tr
                      key={r.run_id}
                      onClick={() => router.push(`/runs/${encodeURIComponent(r.run_id)}`)}
                      style={{ cursor: "pointer" }}
                      role="button"
                      tabIndex={0}
                      onKeyDown={(e) => {
                        if (e.key === "Enter") router.push(`/runs/${encodeURIComponent(r.run_id)}`);
                      }}
                    >
                      <td>
                        <span style={badgeStyle(String(r.status ?? ""))}>{String(r.status ?? "")}</span>
                      </td>
                      <td className="muted" style={{ lineHeight: 1.15 }}>
                        <div>Harmony</div>
                        <div style={{ fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace", fontSize: 12 }}>
                          {r.device_id ? String(r.device_id) : "—"}
                        </div>
                      </td>
                      <td style={{ width: 420, maxWidth: 420 }}>
                        <div style={{ whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                          {String(r.task ?? "") || "（无任务）"}
                        </div>
                        <div
                          className="muted"
                          style={{
                            fontSize: 12,
                            marginTop: 4,
                            whiteSpace: "nowrap",
                            overflow: "hidden",
                            textOverflow: "ellipsis",
                          }}
                        >
                          <Link
                            href={`/runs/${encodeURIComponent(r.run_id)}`}
                            onClick={(e) => e.stopPropagation()}
                            style={{
                              textDecoration: "underline",
                              fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace",
                            }}
                          >
                            {r.run_id}
                          </Link>
                        </div>
                      </td>
                      <td className="muted" style={{ lineHeight: 1.15 }}>
                        {r.created_at ? (
                          <>
                            <div>{String(r.created_at).replace("T", " ").slice(0, 10)}</div>
                            <div>{String(r.created_at).replace("T", " ").slice(11, 19)}</div>
                          </>
                        ) : (
                          "—"
                        )}
                      </td>
                      <td className="muted">{runDurationLabel(r)}</td>
                      <td className="muted">{typeof r.steps === "number" ? r.steps : "—"}</td>
                      <td>
                        <Link
                          href={`/runs/${encodeURIComponent(r.run_id)}`}
                          className="btn"
                          style={{ textDecoration: "none", padding: "6px 8px" }}
                          onClick={(e) => e.stopPropagation()}
                        >
                          打开
                        </Link>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      </section>
    </main>
  );
}
