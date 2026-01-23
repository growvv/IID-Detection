import { promises as fs } from "node:fs";

import { compareBatchIdsDesc, safeBatchId } from "../../../shared/batchId";
import { getRunsRoot } from "../../../lib/repoPaths";

export const runtime = "nodejs";

export async function GET() {
  const runsRoot = getRunsRoot();
  try {
    const entries = await fs.readdir(runsRoot, { withFileTypes: true });
    const batches = entries
      .filter((e) => e.isDirectory())
      .map((e) => safeBatchId(e.name))
      .filter((x): x is string => Boolean(x))
      .sort(compareBatchIdsDesc);
    return Response.json({ batches }, { headers: { "cache-control": "no-store" } });
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    if (msg.includes("ENOENT")) {
      return Response.json({ batches: [] }, { headers: { "cache-control": "no-store" } });
    }
    return new Response(msg, { status: 500 });
  }
}
