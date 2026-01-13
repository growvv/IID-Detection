"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";

type BatchInfo = { id: string; has_unique_issues: boolean; ai_dirs: string[] };

type IssueRow = {
  bundle: string;
  issue_key: string;
  run_id: string;
  task_dir: string;
  step_index: number | null;
  pixel_map_id: string | null;
  excess_mb: number | null;
  ratio_x: number | null;
  annotated_url: string;
  raw_url: string;
  input_excerpt: Record<string, unknown>;
  label: Record<string, unknown> | null;
};

type IssuesResponse = {
  batch: string;
  aiDir: string;
  page: number;
  limit: number;
  total: number;
  has_more: boolean;
  items: IssueRow[];
  facets: {
    bundles: string[];
    app_types: string[];
    scenes: string[];
    regions: string[];
    components: string[];
  };
};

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

function fmtNum(v: unknown, digits = 3) {
  const n = Number(v);
  if (!Number.isFinite(n)) return "—";
  return n.toFixed(digits);
}

function short(s: unknown, max = 80) {
  const t = String(s ?? "").replace(/\s+/g, " ").trim();
  if (!t) return "—";
  if (t.length <= max) return t;
  return t.slice(0, max - 1) + "…";
}

export default function AnalysisPage() {
  const [batches, setBatches] = useState<BatchInfo[]>([]);
  const [batchId, setBatchId] = useState<string>("");
  const [aiDir, setAiDir] = useState<string>("ai_scene_qwen");

  const [showAnnotated, setShowAnnotated] = useState<boolean>(() => {
    if (typeof window === "undefined") return true;
    try {
      const v = localStorage.getItem("autoglm.analysis.showAnnotated");
      if (v === null) return true;
      return v === "1";
    } catch {
      return true;
    }
  });

  const [onlyLabeled, setOnlyLabeled] = useState<boolean>(() => {
    if (typeof window === "undefined") return false;
    try {
      return localStorage.getItem("autoglm.analysis.onlyLabeled") === "1";
    } catch {
      return false;
    }
  });

  const [qInput, setQInput] = useState<string>(() => {
    if (typeof window === "undefined") return "";
    try {
      return localStorage.getItem("autoglm.analysis.q") ?? "";
    } catch {
      return "";
    }
  });
  const [q, setQ] = useState<string>(qInput);

  const [bundle, setBundle] = useState<string>("");
  const [appType, setAppType] = useState<string>("");
  const [scene, setScene] = useState<string>("");
  const [region, setRegion] = useState<string>("");
  const [component, setComponent] = useState<string>("");

  const [page, setPage] = useState<number>(() => {
    if (typeof window === "undefined") return 1;
    try {
      const v = Number(localStorage.getItem("autoglm.analysis.page") ?? "1");
      return Number.isFinite(v) && v > 0 ? Math.floor(v) : 1;
    } catch {
      return 1;
    }
  });
  const limit = 40;

  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string>("");
  const [resp, setResp] = useState<IssuesResponse | null>(null);
  const [selected, setSelected] = useState<IssueRow | null>(null);

  const queryRef = useRef<any>(null);

  async function refreshBatches() {
    const res = await fetch("/api/analysis/batches", { cache: "no-store" });
    if (!res.ok) throw new Error(await res.text());
    const data = (await res.json()) as { batches: BatchInfo[] };
    const list = Array.isArray(data.batches) ? data.batches : [];
    setBatches(list);

    if (!batchId) {
      let next = "";
      try {
        next = localStorage.getItem("autoglm.analysis.batch") ?? "";
      } catch {}
      if (next && !list.find((b) => b.id === next)) next = "";
      if (!next) next = list.find((b) => b.has_unique_issues)?.id ?? "";
      setBatchId(next);
      if (next) {
        const b = list.find((x) => x.id === next);
        const dir = b?.ai_dirs?.includes(aiDir) ? aiDir : b?.ai_dirs?.[0] ?? "ai_scene_qwen";
        setAiDir(dir);
      }
    }
  }

  async function refreshIssues(next?: Partial<{ page: number }>) {
    if (!batchId) return;
    setLoading(true);
    setErr("");
    try {
      const p = next?.page ?? page;
      const qs = new URLSearchParams({
        batch: batchId,
        aiDir,
        page: String(p),
        limit: String(limit),
      });
      if (onlyLabeled) qs.set("onlyLabeled", "1");
      if (q.trim()) qs.set("q", q.trim());
      if (bundle) qs.set("bundle", bundle);
      if (appType) qs.set("app_type", appType);
      if (scene) qs.set("scene", scene);
      if (region) qs.set("region", region);
      if (component) qs.set("component", component);

      const res = await fetch(`/api/analysis/issues?${qs.toString()}`, { cache: "no-store" });
      if (!res.ok) throw new Error(await res.text());
      const data = (await res.json()) as IssuesResponse;
      setResp(data);
      setPage(data.page);
      queryRef.current = { batchId, aiDir, page: data.page, q, bundle, appType, scene, region, component, onlyLabeled };

      try {
        localStorage.setItem("autoglm.analysis.batch", batchId);
        localStorage.setItem("autoglm.analysis.aiDir", aiDir);
        localStorage.setItem("autoglm.analysis.page", String(data.page));
        localStorage.setItem("autoglm.analysis.q", q);
        localStorage.setItem("autoglm.analysis.showAnnotated", showAnnotated ? "1" : "0");
        localStorage.setItem("autoglm.analysis.onlyLabeled", onlyLabeled ? "1" : "0");
      } catch {}
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
      setResp(null);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    refreshBatches().catch(() => {});
    try {
      const v = localStorage.getItem("autoglm.analysis.aiDir");
      if (v) setAiDir(v);
    } catch {}
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!batchId) return;
    // reset page on batch/filters changes
    setPage(1);
    refreshIssues({ page: 1 }).catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [batchId, aiDir, q, bundle, appType, scene, region, component, onlyLabeled]);

  useEffect(() => {
    try {
      localStorage.setItem("autoglm.analysis.showAnnotated", showAnnotated ? "1" : "0");
    } catch {}
  }, [showAnnotated]);

  const items = resp?.items ?? [];
  const facets = resp?.facets;
  const total = resp?.total ?? 0;
  const hasMore = resp?.has_more ?? false;
  const maxPage = useMemo(() => (total ? Math.ceil(total / limit) : 1), [total]);

  function applySearch() {
    setQ(qInput);
    setPage(1);
  }

  return (
    <div className="container">
      <div className="row" style={{ marginBottom: 12 }}>
        <div style={{ display: "flex", alignItems: "baseline", gap: 10 }}>
          <h1 style={{ margin: 0, fontSize: 20 }}>AI 场景/区域/组件验收</h1>
          <Link href="/" className="muted" style={{ fontSize: 13 }}>
            返回首页
          </Link>
        </div>
        <div className="muted" style={{ fontSize: 12 }}>
          batch={batchId || "—"} · total={total}
        </div>
      </div>

      <div style={{ display: "grid", gap: 12 }}>
        <div className="panel" style={{ display: "grid", gap: 10 }}>
          <div className="grid-2">
            <Field label="批次（analysis/<batch>）">
              <select
                className="input"
                value={batchId}
                onChange={(e) => {
                  setBatchId(e.target.value);
                  setSelected(null);
                }}
              >
                <option value="">请选择批次</option>
                {batches.map((b) => (
                  <option key={b.id} value={b.id} disabled={!b.has_unique_issues}>
                    {b.id}
                    {!b.has_unique_issues ? " (缺 unique_issues)" : ""}
                  </option>
                ))}
              </select>
            </Field>

            <Field label="AI 结果目录（analysis/<batch>/<aiDir>）">
              <select className="input" value={aiDir} onChange={(e) => setAiDir(e.target.value)}>
                {(() => {
                  const cur = batches.find((b) => b.id === batchId);
                  const dirs = cur?.ai_dirs?.length ? cur.ai_dirs : ["ai_scene_qwen"];
                  return dirs.map((d) => (
                    <option key={d} value={d}>
                      {d}
                    </option>
                  ));
                })()}
              </select>
            </Field>
          </div>

          <div className="grid-3">
            <label style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <input type="checkbox" checked={showAnnotated} onChange={(e) => setShowAnnotated(e.target.checked)} />
              <span style={{ fontSize: 13 }}>显示标注</span>
            </label>
            <label style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <input type="checkbox" checked={onlyLabeled} onChange={(e) => setOnlyLabeled(e.target.checked)} />
              <span style={{ fontSize: 13 }}>只看已打标</span>
            </label>
          </div>

          <div className="grid-2">
            <Field label="搜索（bundle/issue_key/像素ID/理由/组件等）">
              <div style={{ display: "flex", gap: 8 }}>
                <input
                  className="input"
                  value={qInput}
                  onChange={(e) => setQInput(e.target.value)}
                  placeholder="例如：alipay / 首页 / 头像 / pm:0x..."
                />
                <button className="btn" onClick={applySearch} disabled={loading}>
                  搜索
                </button>
              </div>
            </Field>

            <Field label="Bundle">
              <select className="input" value={bundle} onChange={(e) => setBundle(e.target.value)}>
                <option value="">全部</option>
                {facets?.bundles?.map((b) => (
                  <option key={b} value={b}>
                    {b}
                  </option>
                ))}
              </select>
            </Field>
          </div>

          <div className="grid-3">
            <Field label="app_type">
              <select className="input" value={appType} onChange={(e) => setAppType(e.target.value)}>
                <option value="">全部</option>
                {facets?.app_types?.map((x) => (
                  <option key={x} value={x}>
                    {x}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="scene">
              <select className="input" value={scene} onChange={(e) => setScene(e.target.value)}>
                <option value="">全部</option>
                {facets?.scenes?.map((x) => (
                  <option key={x} value={x}>
                    {x}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="region">
              <select className="input" value={region} onChange={(e) => setRegion(e.target.value)}>
                <option value="">全部</option>
                {facets?.regions?.map((x) => (
                  <option key={x} value={x}>
                    {x}
                  </option>
                ))}
              </select>
            </Field>
          </div>

          <Field label="component">
            <select className="input" value={component} onChange={(e) => setComponent(e.target.value)}>
              <option value="">全部</option>
              {facets?.components?.map((x) => (
                <option key={x} value={x}>
                  {x}
                </option>
              ))}
            </select>
          </Field>

          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
            <div className="muted" style={{ fontSize: 12 }}>
              {loading ? "加载中…" : err ? `错误：${err}` : `page ${page}/${maxPage} · items ${items.length}/${total}`}
            </div>
            <div style={{ display: "flex", gap: 8 }}>
              <button className="btn" disabled={loading || page <= 1} onClick={() => refreshIssues({ page: page - 1 })}>
                上一页
              </button>
              <button className="btn" disabled={loading || !hasMore} onClick={() => refreshIssues({ page: page + 1 })}>
                下一页
              </button>
            </div>
          </div>
        </div>

        <div className="panel" style={{ overflow: "hidden" }}>
          <div style={{ display: "grid", gap: 10 }}>
            {items.map((it) => {
              const label = (it.label ?? {}) as any;
              const imgSrc = showAnnotated && it.annotated_url ? it.annotated_url : it.raw_url || it.annotated_url;
              return (
                <button
                  key={`${it.bundle}||${it.issue_key}`}
                  className="panel"
                  style={{
                    textAlign: "left",
                    cursor: "pointer",
                    display: "grid",
                    gridTemplateColumns: "140px 1fr",
                    gap: 10,
                    padding: 10,
                    background: selected?.issue_key === it.issue_key ? "rgba(124,92,255,0.18)" : undefined,
                  }}
                  onClick={() => setSelected(it)}
                >
                  <div style={{ borderRadius: 10, overflow: "hidden", border: "1px solid var(--border)" }}>
                    {imgSrc ? (
                      // eslint-disable-next-line @next/next/no-img-element
                      <img src={imgSrc} alt="issue" style={{ width: "100%", height: 88, objectFit: "cover" }} />
                    ) : (
                      <div className="muted" style={{ padding: 10, fontSize: 12 }}>
                        no image
                      </div>
                    )}
                  </div>
                  <div style={{ display: "grid", gap: 6 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", gap: 10 }}>
                      <div style={{ fontWeight: 900, fontSize: 13 }}>{it.bundle}</div>
                      <div className="muted" style={{ fontSize: 12 }}>
                        step {it.step_index ?? "—"} · excess {fmtNum(it.excess_mb, 2)} MB · ratio {fmtNum(it.ratio_x, 1)}x
                      </div>
                    </div>
                    <div className="muted" style={{ fontSize: 12 }}>
                      {it.issue_key} · {it.pixel_map_id || "—"}
                    </div>
                    <div style={{ fontSize: 13 }}>
                      {(label.app_type as string) || "—"} / {(label.scene as string) || "—"} / {(label.region as string) || "—"} /{" "}
                      {(label.component as string) || "—"}
                    </div>
                    <div className="muted" style={{ fontSize: 12 }}>
                      task: {short(label.task, 60)} · detail: {short(label.component_detail, 60)} · reason: {short(label.reason, 80)}
                    </div>
                  </div>
                </button>
              );
            })}

            {!items.length && !loading && (
              <div className="muted" style={{ padding: 12, fontSize: 13 }}>
                暂无数据（可能 AI 结果尚未生成，或过滤条件过严）。
              </div>
            )}
          </div>
        </div>
      </div>

      {selected && (
        <div
          role="dialog"
          aria-modal="true"
          onClick={() => setSelected(null)}
          style={{
            position: "fixed",
            inset: 0,
            background: "rgba(0,0,0,0.65)",
            display: "grid",
            placeItems: "center",
            padding: 16,
            zIndex: 50,
          }}
        >
          <div
            className="panel"
            onClick={(e) => e.stopPropagation()}
            style={{ width: "min(1120px, 96vw)", maxHeight: "92vh", overflow: "auto", display: "grid", gap: 12 }}
          >
            <div className="row">
              <div style={{ display: "grid", gap: 4 }}>
                <div style={{ fontWeight: 900 }}>{selected.bundle}</div>
                <div className="muted" style={{ fontSize: 12 }}>
                  {selected.issue_key} · step {selected.step_index ?? "—"} · excess {fmtNum(selected.excess_mb, 2)} MB · ratio{" "}
                  {fmtNum(selected.ratio_x, 1)}x
                </div>
              </div>
              <button className="btn" onClick={() => setSelected(null)}>
                关闭
              </button>
            </div>

            <div className="grid-2">
              <div style={{ borderRadius: 12, overflow: "hidden", border: "1px solid var(--border)" }}>
                {(() => {
                  const imgSrc =
                    showAnnotated && selected.annotated_url ? selected.annotated_url : selected.raw_url || selected.annotated_url;
                  return imgSrc ? (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img src={imgSrc} alt="issue" style={{ width: "100%", height: "auto", display: "block" }} />
                  ) : (
                    <div className="muted" style={{ padding: 12 }}>
                      no image
                    </div>
                  );
                })()}
              </div>

              <div style={{ display: "grid", gap: 10 }}>
                <div className="panel" style={{ padding: 12 }}>
                  <div style={{ fontWeight: 900, marginBottom: 8 }}>AI 标注</div>
                  <pre className="pre" style={{ maxHeight: 240 }}>
                    {JSON.stringify(selected.label ?? {}, null, 2)}
                  </pre>
                </div>
                <div className="panel" style={{ padding: 12 }}>
                  <div style={{ fontWeight: 900, marginBottom: 8 }}>输入信息（节选）</div>
                  <pre className="pre" style={{ maxHeight: 240 }}>
                    {JSON.stringify(selected.input_excerpt ?? {}, null, 2)}
                  </pre>
                </div>
                <div className="panel" style={{ padding: 12 }}>
                  <div style={{ fontWeight: 900, marginBottom: 8 }}>Run 链接</div>
                  <div className="muted" style={{ fontSize: 12, marginBottom: 8 }}>
                    run_id: {selected.run_id || "—"}
                  </div>
                  <Link href={`/runs/${encodeURIComponent(selected.run_id)}`} className="btn" style={{ display: "inline-block" }}>
                    打开 run 详情
                  </Link>
                </div>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
