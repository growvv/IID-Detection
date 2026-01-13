import { promises as fs } from "node:fs";
import path from "node:path";

import { getRunsRoot } from "../../../lib/repoPaths";

export const runtime = "nodejs";

type RunMeta = Record<string, unknown> & {
  run_id?: string;
  created_at?: string;
  updated_at?: string;
};

async function safeReadJson(filePath: string) {
  try {
    const raw = await fs.readFile(filePath, "utf-8");
    return JSON.parse(raw) as RunMeta;
  } catch {
    return null;
  }
}

type RunDirEntry = {
  run_id: string;
  dir: string;
  meta: RunMeta;
};

function safeSegment(seg: string) {
  if (!/^[a-zA-Z0-9._-]+$/.test(seg)) return false;
  if (seg === "." || seg === "..") return false;
  return true;
}

async function collectRuns(runsRoot: string) {
  const out: RunDirEntry[] = [];
  const stack: Array<{ dir: string; relParts: string[]; depth: number }> = [{ dir: runsRoot, relParts: [], depth: 0 }];
  const maxDepth = 4;

  while (stack.length) {
    const cur = stack.pop()!;
    if (cur.depth > maxDepth) continue;

    let entries: any[] = [];
    try {
      entries = await fs.readdir(cur.dir, { withFileTypes: true });
    } catch {
      continue;
    }

    for (const ent of entries) {
      if (!ent.isDirectory()) continue;
      const name = String(ent.name);
      if (!safeSegment(name)) continue;
      if (name === "files") continue;

      const childDir = path.join(cur.dir, name);
      const relParts = [...cur.relParts, name];
      const meta = await safeReadJson(path.join(childDir, "meta.json"));
      if (meta) {
        const runId = relParts.join("~");
        out.push({ run_id: runId, dir: childDir, meta });
      }
      stack.push({ dir: childDir, relParts, depth: cur.depth + 1 });
    }
  }

  return out;
}

function parsePositiveInt(v: string | null, fallback: number) {
  if (!v) return fallback;
  const n = Number(v);
  if (!Number.isFinite(n)) return fallback;
  const i = Math.floor(n);
  if (i <= 0) return fallback;
  return i;
}

function safeBatchId(v: string) {
  // Matches scripts/batch_harmony_app_tester.py batch_id: YYYYMMDD_HHMMSS
  if (!/^\d{8}_\d{6}$/.test(v)) return null;
  return v;
}

function parseQuery(raw: string | null) {
  const q = (raw ?? "").trim();
  if (!q) return null;
  if (q.startsWith("/") && q.lastIndexOf("/") > 0) {
    const last = q.lastIndexOf("/");
    const body = q.slice(1, last);
    const flags = q.slice(last + 1);
    try {
      return { kind: "regex" as const, re: new RegExp(body, flags) };
    } catch {
      // fall back to plain text
    }
  }
  return { kind: "text" as const, text: q.toLowerCase() };
}

function matchesQuery(entry: RunDirEntry, q: ReturnType<typeof parseQuery>) {
  if (!q) return true;
  const meta = entry.meta ?? ({} as any);
  const fields = [
    entry.run_id,
    String(meta.status ?? ""),
    String(meta.device_id ?? ""),
    String(meta.bundle_name ?? ""),
    String(meta.ability ?? ""),
    String(meta.task ?? ""),
    String(meta.message ?? ""),
  ];
  const hay = fields.join(" | ");
  if (q.kind === "regex") return q.re.test(hay);
  return hay.toLowerCase().includes(q.text);
}

export async function GET(req: Request) {
  const url = new URL(req.url);
  const page = parsePositiveInt(url.searchParams.get("page"), 1);
  const limit = Math.min(parsePositiveInt(url.searchParams.get("limit"), 50), 200);
  const offset = (page - 1) * limit;

  const batch = url.searchParams.get("batch");
  const batchId = batch ? safeBatchId(batch) : null;
  const q = parseQuery(url.searchParams.get("q"));
  const runsRoot = batchId ? path.join(getRunsRoot(), batchId) : getRunsRoot();
  try {
    let runs = await collectRuns(runsRoot);
    if (batchId) {
      runs = runs.map((r) => ({ ...r, run_id: `${batchId}~${r.run_id}` }));
    }
    runs = runs.filter((r) => matchesQuery(r, q));
    const total = runs.length;

    runs.sort((a, b) => {
      const ta = Date.parse(String(a.meta.created_at ?? "")) || 0;
      const tb = Date.parse(String(b.meta.created_at ?? "")) || 0;
      if (tb !== ta) return tb - ta;
      return b.run_id.localeCompare(a.run_id);
    });

    const pageRuns = runs.slice(offset, offset + limit);
    const metas: RunMeta[] = pageRuns.map((r) => ({ ...r.meta, run_id: r.run_id }));
    const has_more = offset + pageRuns.length < total;

    return Response.json(
      { runs: metas, page, limit, total, has_more, batch: batchId },
      { headers: { "cache-control": "no-store" } },
    );
  } catch (e) {
    // If root doesn't exist yet, return empty list.
    const msg = e instanceof Error ? e.message : String(e);
    if (msg.includes("ENOENT")) {
      return Response.json(
        { runs: [], page, limit, total: 0, has_more: false, batch: batchId },
        { headers: { "cache-control": "no-store" } },
      );
    }
    return new Response(msg, { status: 500 });
  }
}
