import { promises as fs } from "node:fs";
import path from "node:path";

import { getRunsRoot } from "../../../lib/repoPaths";

export const runtime = "nodejs";

function isBatchDirName(name: string) {
  return /^\d{8}_\d{6}$/.test(name);
}

export async function GET() {
  const runsRoot = getRunsRoot();
  try {
    const entries = await fs.readdir(runsRoot, { withFileTypes: true });
    const batches = entries
      .filter((e) => e.isDirectory() && isBatchDirName(e.name))
      .map((e) => e.name)
      .sort((a, b) => b.localeCompare(a));
    return Response.json({ batches }, { headers: { "cache-control": "no-store" } });
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    if (msg.includes("ENOENT")) {
      return Response.json({ batches: [] }, { headers: { "cache-control": "no-store" } });
    }
    return new Response(msg, { status: 500 });
  }
}

