import { execFile } from "node:child_process";
import { promisify } from "node:util";

const execFileAsync = promisify(execFile);

export const runtime = "nodejs";

export async function GET() {
  try {
    const { stdout } = await execFileAsync("hdc", ["list", "targets"], {
      timeout: 8000,
    });
    const devices = stdout
      .split(/\r?\n/g)
      .map((s) => s.trim())
      .filter(Boolean)
      .map((id) => ({ id }));

    return Response.json({ devices }, { headers: { "cache-control": "no-store" } });
  } catch (e) {
    const message = e instanceof Error ? e.message : String(e);
    return new Response(message, { status: 500 });
  }
}

