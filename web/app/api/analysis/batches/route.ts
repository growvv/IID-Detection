import { promises as fs } from "node:fs";
import path from "node:path";

import { getAnalysisRoot } from "../../../../lib/repoPaths";

export const runtime = "nodejs";

function safeBatchId(v: string) {
  if (!/^\d{8}_\d{6}$/.test(v)) return null;
  return v;
}

async function exists(p: string) {
  try {
    await fs.stat(p);
    return true;
  } catch {
    return false;
  }
}

async function isDir(p: string) {
  try {
    const st = await fs.stat(p);
    return st.isDirectory();
  } catch {
    return false;
  }
}

export async function GET() {
  const root = getAnalysisRoot();
  let entries: any[] = [];
  try {
    entries = await fs.readdir(root, { withFileTypes: true });
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    if (msg.includes("ENOENT")) {
      return Response.json({ batches: [] }, { headers: { "cache-control": "no-store" } });
    }
    return new Response(msg, { status: 500 });
  }

  const batches: Array<{ id: string; has_unique_issues: boolean; ai_dirs: string[] }> = [];
  for (const ent of entries) {
    if (!ent.isDirectory()) continue;
    const name = String(ent.name);
    const id = safeBatchId(name);
    if (!id) continue;
    const batchDir = path.join(root, id);
    const hasUnique = await exists(path.join(batchDir, "data", "unique_issues.json"));

    const aiDirs: string[] = [];
    try {
      const subs = await fs.readdir(batchDir, { withFileTypes: true });
      for (const sub of subs) {
        if (!sub.isDirectory()) continue;
        const subName = String(sub.name);
        if (!/^[a-zA-Z0-9._-]+$/.test(subName)) continue;
        const hasData = await exists(path.join(batchDir, subName, "data", "issues_labeled.json"));
        const hasRaw = await isDir(path.join(batchDir, subName, "raw"));
        if (hasData || hasRaw) {
          aiDirs.push(subName);
        }
      }
    } catch {}

    batches.push({ id, has_unique_issues: hasUnique, ai_dirs: aiDirs.sort() });
  }

  batches.sort((a, b) => b.id.localeCompare(a.id));
  return Response.json({ batches }, { headers: { "cache-control": "no-store" } });
}
