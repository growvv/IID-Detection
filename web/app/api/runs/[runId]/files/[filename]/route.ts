import { promises as fs } from "node:fs";
import path from "node:path";

import { getRunsRoot } from "../../../../../../lib/repoPaths";

export const runtime = "nodejs";

function safeRunId(runId: string) {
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

function safeFilename(filename: string) {
  // Only allow basename, no slashes.
  if (!/^[a-zA-Z0-9._-]+$/.test(filename)) return null;
  return filename;
}

export async function GET(
  _req: Request,
  { params }: { params: { runId: string; filename: string } },
) {
  const runId = safeRunId(params.runId);
  const filename = safeFilename(params.filename);
  if (!runId || !filename) return new Response("Invalid path", { status: 400 });

  const runsRoot = getRunsRoot();
  const parts = safeSegmentsFromRunId(runId);
  if (!parts) return new Response("Invalid path", { status: 400 });
  const filePath = path.join(runsRoot, ...parts, "files", filename);
  try {
    const data = await fs.readFile(filePath);
    const ext = path.extname(filename).toLowerCase();
    const contentType =
      ext === ".png"
        ? "image/png"
        : ext === ".jpg" || ext === ".jpeg"
          ? "image/jpeg"
          : ext === ".json"
            ? "application/json; charset=utf-8"
            : "application/octet-stream";

    return new Response(data, {
      headers: { "content-type": contentType, "cache-control": "no-store" },
    });
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    if (msg.includes("ENOENT")) return new Response("Not found", { status: 404 });
    return new Response(msg, { status: 500 });
  }
}
