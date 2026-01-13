import { promises as fs } from "node:fs";
import path from "node:path";

import { getRunsRoot } from "../../../../lib/repoPaths";

export const runtime = "nodejs";

function safeRunId(runId: string) {
  // Directory traversal guard: allow simple ids and "~" (used as a path separator encoding).
  if (!/^[a-zA-Z0-9._~-]+$/.test(runId)) return null;
  if (runId.includes("..")) return null;
  return runId;
}

function safeSegmentsFromRunId(runId: string) {
  if (!runId.includes("~")) return [runId];
  const parts = runId.split("~").filter(Boolean);
  if (parts.length === 0) return null;
  for (const p of parts) {
    if (!/^[a-zA-Z0-9._-]+$/.test(p)) return null;
    if (p === "." || p === "..") return null;
  }
  return parts;
}

async function findRunDirById(runsRoot: string, runId: string) {
  const direct = path.join(runsRoot, runId);
  try {
    const st = await fs.stat(direct);
    if (st.isDirectory()) return direct;
  } catch {}

  const parts = safeSegmentsFromRunId(runId);
  if (parts) {
    const nested = path.join(runsRoot, ...parts);
    try {
      const st = await fs.stat(nested);
      if (st.isDirectory()) return nested;
    } catch {}
  }

  return null;
}

export async function GET(
  _req: Request,
  { params }: { params: { runId: string } },
) {
  const runId = safeRunId(params.runId);
  if (!runId) return new Response("Invalid runId", { status: 400 });

  const runsRoot = getRunsRoot();
  const dir = await findRunDirById(runsRoot, runId);
  if (!dir) return new Response("Not found", { status: 404 });

  try {
    const metaRaw = await fs.readFile(path.join(dir, "meta.json"), "utf-8");
    const meta = JSON.parse(metaRaw) as Record<string, unknown>;

    let events: unknown[] = [];
    try {
      const ndjson = await fs.readFile(path.join(dir, "events.ndjson"), "utf-8");
      events = ndjson
        .split(/\r?\n/g)
        .map((l) => l.trim())
        .filter(Boolean)
        .map((l) => {
          try {
            return JSON.parse(l) as unknown;
          } catch {
            return null;
          }
        })
        .filter(Boolean) as unknown[];
    } catch {
      events = [];
    }

    return Response.json(
      { run_id: runId, meta, events },
      { headers: { "cache-control": "no-store" } },
    );
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    if (msg.includes("ENOENT")) return new Response("Not found", { status: 404 });
    return new Response(msg, { status: 500 });
  }
}
