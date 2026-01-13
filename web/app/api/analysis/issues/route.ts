import { promises as fs } from "node:fs";
import path from "node:path";

import { getAnalysisRoot } from "../../../../lib/repoPaths";

export const runtime = "nodejs";

function safeBatchId(v: string) {
  if (!/^\d{8}_\d{6}$/.test(v)) return null;
  return v;
}

function safeDirName(v: string) {
  if (!/^[a-zA-Z0-9._-]+$/.test(v)) return null;
  if (v === "." || v === "..") return null;
  return v;
}

function parsePositiveInt(v: string | null, fallback: number) {
  if (!v) return fallback;
  const n = Number(v);
  if (!Number.isFinite(n)) return fallback;
  const i = Math.floor(n);
  if (i <= 0) return fallback;
  return i;
}

function lower(s: unknown) {
  return String(s ?? "").toLowerCase();
}

function issueKey(issue: any): string {
  const pm = issue?.pixel_map_id;
  if (typeof pm === "string" && pm.trim()) return `pm:${pm.trim()}`;
  const fr = issue?.frame_rect_str;
  const ri = issue?.rendered_image_info_str;
  if (typeof fr === "string" && typeof ri === "string" && fr.trim() && ri.trim()) {
    const norm = (x: string) => x.split(/\s+/g).filter(Boolean).join(" ");
    return `sig:${norm(fr)}|${norm(ri)}`;
  }
  return `fallback:${String(issue?._run_id ?? "")}:${String(issue?.node_id ?? "")}:${String(issue?.step_index ?? "")}`;
}

type UniqueIssue = Record<string, any> & {
  _bundle?: string;
  _run_id?: string;
  annotated_screenshot_file?: string;
  screenshot_file?: string;
  pixel_map_id?: string;
  step_index?: number;
  excess_mb?: number;
  ratio_x?: number;
};

type LabeledRow = Record<string, any> & {
  bundle?: string;
  issue_key?: string;
  app_type?: string;
  task?: string;
  scene?: string;
  region?: string;
  component?: string;
  component_detail?: string;
  confidence?: number;
  reason?: string;
};

async function safeReadJson(filePath: string) {
  try {
    const raw = await fs.readFile(filePath, "utf-8");
    return JSON.parse(raw) as any;
  } catch {
    return null;
  }
}

async function loadLabelsFromRaw(rawRoot: string, bundleFilter: string) {
  const out: LabeledRow[] = [];
  let bundleDirs: string[] = [];
  try {
    const ents = await fs.readdir(rawRoot, { withFileTypes: true });
    bundleDirs = ents.filter((e) => e.isDirectory()).map((e) => String(e.name));
  } catch {
    return out;
  }
  if (bundleFilter) bundleDirs = bundleDirs.filter((d) => d === bundleFilter);

  for (const b of bundleDirs) {
    if (!/^[a-zA-Z0-9._-]+$/.test(b)) continue;
    const dir = path.join(rawRoot, b);
    let files: string[] = [];
    try {
      files = (await fs.readdir(dir)).filter((x) => x.endsWith(".json"));
    } catch {
      continue;
    }
    for (const fn of files) {
      if (!/^[a-zA-Z0-9._-]+\.json$/.test(fn)) continue;
      const obj = await safeReadJson(path.join(dir, fn));
      if (!obj || typeof obj !== "object") continue;
      const k = String((obj as any).issue_key ?? "").trim();
      if (!k) continue;
      out.push({ bundle: b, issue_key: k, ...obj });
    }
  }

  return out;
}

function matchQueryText(hay: string, q: string) {
  if (!q) return true;
  return hay.includes(q);
}

export async function GET(req: Request) {
  const url = new URL(req.url);
  const batch = safeBatchId(url.searchParams.get("batch") ?? "");
  if (!batch) return new Response("Missing/invalid batch", { status: 400 });
  const aiDir = safeDirName(url.searchParams.get("aiDir") ?? "ai_scene_qwen") ?? "ai_scene_qwen";

  const page = parsePositiveInt(url.searchParams.get("page"), 1);
  const limit = Math.min(parsePositiveInt(url.searchParams.get("limit"), 50), 200);
  const offset = (page - 1) * limit;

  const q = lower(url.searchParams.get("q") ?? "").trim();
  const bundleFilter = (url.searchParams.get("bundle") ?? "").trim();
  const appTypeFilter = (url.searchParams.get("app_type") ?? "").trim();
  const sceneFilter = (url.searchParams.get("scene") ?? "").trim();
  const regionFilter = (url.searchParams.get("region") ?? "").trim();
  const componentFilter = (url.searchParams.get("component") ?? "").trim();
  const onlyLabeled = (url.searchParams.get("onlyLabeled") ?? "").trim() === "1";

  const root = getAnalysisRoot();
  const batchDir = path.join(root, batch);
  const uniquePath = path.join(batchDir, "data", "unique_issues.json");
  const labelsPath = path.join(batchDir, aiDir, "data", "issues_labeled.json");

  const unique = (await safeReadJson(uniquePath)) as UniqueIssue[] | null;
  if (!Array.isArray(unique)) return new Response(`Missing/invalid ${uniquePath}`, { status: 404 });

  const labeled = (await safeReadJson(labelsPath)) as LabeledRow[] | null;
  let labels: LabeledRow[] = Array.isArray(labeled) ? labeled : [];
  if (!labels.length) {
    // Support in-progress labeling: fallback to per-issue raw JSON cache.
    labels = await loadLabelsFromRaw(path.join(batchDir, aiDir, "raw"), bundleFilter);
  }

  const labelByKey = new Map<string, LabeledRow>();
  for (const r of labels) {
    const b = typeof r.bundle === "string" ? r.bundle : "";
    const k = typeof r.issue_key === "string" ? r.issue_key : "";
    if (!b || !k) continue;
    labelByKey.set(`${b}||${k}`, r);
  }

  const merged: any[] = [];
  for (const it of unique) {
    const bundle = String(it._bundle ?? it.current_app ?? "").trim();
    if (!bundle) continue;
    if (bundleFilter && bundle !== bundleFilter) continue;

    const k = issueKey(it);
    const label = labelByKey.get(`${bundle}||${k}`) ?? null;
    if (onlyLabeled && !label) continue;
    if (appTypeFilter && String(label?.app_type ?? "") !== appTypeFilter) continue;
    if (sceneFilter && String(label?.scene ?? "") !== sceneFilter) continue;
    if (regionFilter && String(label?.region ?? "") !== regionFilter) continue;
    if (componentFilter && String(label?.component ?? "") !== componentFilter) continue;

    const runId = String(it._run_id ?? "").trim();
    const annotated = typeof it.annotated_screenshot_file === "string" ? it.annotated_screenshot_file : "";
    const raw = typeof it.screenshot_file === "string" ? it.screenshot_file : "";

    const annotatedUrl =
      runId && annotated ? `/api/runs/${encodeURIComponent(runId)}/files/${encodeURIComponent(annotated)}` : "";
    const rawUrl = runId && raw ? `/api/runs/${encodeURIComponent(runId)}/files/${encodeURIComponent(raw)}` : "";

    const qHay = lower(
      [
        bundle,
        k,
        it.pixel_map_id,
        it.frame_rect_str,
        it.rendered_image_info_str,
        label?.app_type,
        label?.task,
        label?.scene,
        label?.region,
        label?.component,
        label?.component_detail,
        label?.reason,
      ].join(" | "),
    );
    if (!matchQueryText(qHay, q)) continue;

    merged.push({
      bundle,
      issue_key: k,
      run_id: runId,
      task_dir: String(PathLikeName(it._run_id) ?? ""),
      step_index: it.step_index ?? null,
      pixel_map_id: it.pixel_map_id ?? null,
      excess_mb: it.excess_mb ?? null,
      ratio_x: it.ratio_x ?? null,
      annotated_url: annotatedUrl,
      raw_url: rawUrl,
      screenshot_file: raw || null,
      annotated_screenshot_file: annotated || null,
      input_excerpt: {
        bounds_rect: it.bounds_rect ?? null,
        frame_rect_str: it.frame_rect_str ?? null,
        rendered_image_info_str: it.rendered_image_info_str ?? null,
        frame_size: it.frame_size ?? null,
        rendered_size: it.rendered_size ?? null,
        rendered_byte_count: it.rendered_byte_count ?? null,
        node_id: it.node_id ?? null,
        path: it.path ?? null,
      },
      label,
    });
  }

  merged.sort((a, b) => {
    const ea = Number(a.excess_mb ?? 0);
    const eb = Number(b.excess_mb ?? 0);
    if (eb !== ea) return eb - ea;
    return String(a.bundle).localeCompare(String(b.bundle));
  });

  const total = merged.length;
  const pageItems = merged.slice(offset, offset + limit);
  const has_more = offset + pageItems.length < total;

  // Also return facet values to help UI build filters.
  const bundles = Array.from(new Set(unique.map((x) => String((x as any)._bundle ?? (x as any).current_app ?? "")).filter(Boolean))).sort();
  const app_types = Array.from(new Set(labels.map((x) => String((x as any).app_type ?? "")).filter(Boolean))).sort();
  const scenes = Array.from(new Set(labels.map((x) => String((x as any).scene ?? "")).filter(Boolean))).sort();
  const regions = Array.from(new Set(labels.map((x) => String((x as any).region ?? "")).filter(Boolean))).sort();
  const components = Array.from(new Set(labels.map((x) => String((x as any).component ?? "")).filter(Boolean))).sort();

  return Response.json(
    {
      batch,
      aiDir,
      page,
      limit,
      total,
      has_more,
      items: pageItems,
      facets: { bundles, app_types, scenes, regions, components },
    },
    { headers: { "cache-control": "no-store" } },
  );
}

function PathLikeName(runId: unknown): string | null {
  const s = String(runId ?? "");
  if (!s) return null;
  const parts = s.split("~").filter(Boolean);
  return parts.length ? parts[parts.length - 1]! : s;
}
