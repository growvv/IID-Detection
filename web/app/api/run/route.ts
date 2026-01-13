import { spawn } from "node:child_process";
import { createWriteStream, existsSync, mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import { TextDecoder } from "node:util";

import { getRepoRoot, getRunsRoot } from "../../../lib/repoPaths";

export const runtime = "nodejs";

type RunRequest = {
  deviceType?: "hdc" | "adb";
  deviceId?: string;
  mode?: "task" | "explore" | "monkey";
  seed?: number;
  task?: string;
  baseUrl?: string;
  model?: string;
  apiKey?: string;
  maxSteps?: number;
  delayS?: number;
  imageSizeAnalyze?: boolean;
};

function runIdNow() {
  const ts = new Date()
    .toISOString()
    .replace(/[-:]/g, "")
    .replace(/\..+/, "")
    .replace("T", "_");
  const rand = Math.random().toString(16).slice(2, 10);
  return `${ts}_${rand}`;
}

function findPython(root: string) {
  const fromEnv = process.env.PHONE_AGENT_PYTHON;
  if (fromEnv) return fromEnv;
  // Windows: .venv\Scripts\python.exe
  const venvPyWin = path.join(root, ".venv", "Scripts", "python.exe");
  if (existsSync(venvPyWin)) return venvPyWin;
  // Linux/Mac: .venv/bin/python
  const venvPy = path.join(root, ".venv", "bin", "python");
  if (existsSync(venvPy)) return venvPy;
  // Fallback: try python first (Windows), then python3 (Linux/Mac)
  return process.platform === "win32" ? "python" : "python3";
}

export async function POST(req: Request) {
  let body: RunRequest;
  try {
    body = (await req.json()) as RunRequest;
  } catch {
    return new Response("Invalid JSON", { status: 400 });
  }

  const mode = (body.mode ?? "task").trim() as RunRequest["mode"];
  const seed = Number(body.seed ?? 0) || 0;
  const task = (body.task ?? "").trim();
  const baseUrl = (body.baseUrl ?? "").trim();
  const model = (body.model ?? "").trim();

  const needModel = mode !== "monkey";
  if (mode === "task" && !task) return new Response("Missing task", { status: 400 });
  if (needModel && !baseUrl) return new Response("Missing baseUrl", { status: 400 });
  if (needModel && !model) return new Response("Missing model", { status: 400 });

  const root = getRepoRoot();
  const python = findPython(root);
  const script = path.join(root, "scripts", "web_run_task.py");

  const delayS = Math.max(0, Math.min(60, Number(body.delayS) || 0));

  const runId = runIdNow();
  const runDir = path.join(getRunsRoot(), runId);
  const filesDir = path.join(runDir, "files");
  mkdirSync(filesDir, { recursive: true });

  const metaPath = path.join(runDir, "meta.json");
  const eventsPath = path.join(runDir, "events.ndjson");

  const args: string[] = [
    script,
    "--run-dir",
    runDir,
    "--device-type",
    body.deviceType ?? "hdc",
    "--mode",
    (mode ?? "task") as string,
    "--max-steps",
    String(body.maxSteps ?? 12),
    "--delay-s",
    String(delayS),
  ];

  if (seed) args.push("--seed", String(seed));
  if (needModel) {
    args.push("--base-url", baseUrl, "--model", model);
  }
  if (task) {
    args.push("--task", task);
  }

  const apiKey = body.apiKey ?? "EMPTY";
  if (needModel) args.push("--apikey", apiKey);

  if (body.deviceId) {
    args.push("--device-id", body.deviceId);
  }

  if (body.imageSizeAnalyze === true) {
    args.push("--image-size-analyze");
  } else if (body.imageSizeAnalyze === false) {
    args.push("--no-image-size-analyze");
  }

  const meta: Record<string, unknown> = {
    run_id: runId,
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
    mode: mode ?? "task",
    seed,
    task: task || (mode === "explore" ? "[explore]" : mode === "monkey" ? "[monkey]" : ""),
    base_url: needModel ? baseUrl : null,
    model: needModel ? model : null,
    device_type: body.deviceType ?? "hdc",
    device_id: body.deviceId ?? null,
    max_steps: body.maxSteps ?? 12,
    delay_s: delayS,
    image_size_analyze: body.imageSizeAnalyze ?? null,
    status: "RUNNING",
  };
  writeFileSync(metaPath, JSON.stringify(meta, null, 2));
  const eventsStream = createWriteStream(eventsPath, { flags: "a" });

  const encoder = new TextEncoder();

  function persistEvent(evt: Record<string, unknown>) {
    try {
      eventsStream.write(JSON.stringify(evt) + "\n");
    } catch {}
  }

  function persistMeta(patch: Record<string, unknown>) {
    try {
      Object.assign(meta, patch, { updated_at: new Date().toISOString() });
      writeFileSync(metaPath, JSON.stringify(meta, null, 2));
    } catch {}
  }

  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      persistEvent({ type: "run", ts: new Date().toISOString(), run_id: runId });
      controller.enqueue(
        encoder.encode(
          JSON.stringify({ type: "run", ts: new Date().toISOString(), run_id: runId }) +
            "\n",
        ),
      );

      const child = spawn(python, args, {
        cwd: root,
        env: {
          ...process.env,
          // Ensure python can find local editable install if needed.
          PYTHONUNBUFFERED: "1",
          // Force UTF-8 encoding on Windows to avoid garbled Chinese characters
          PYTHONUTF8: "1",
          PYTHONIOENCODING: "utf-8",
        },
        stdio: ["ignore", "pipe", "pipe"],
      });

      const abort = () => {
        persistEvent({ type: "abort", ts: new Date().toISOString(), message: "Client aborted" });
        persistMeta({ status: "ABORTED" });
        try {
          child.kill("SIGKILL");
        } catch {}
      };

      req.signal.addEventListener("abort", abort);

      const decoder = new TextDecoder("utf-8");
      let textBuffer = "";

      function handleLine(line: string) {
        const trimmed = line.trim();
        if (!trimmed) return;
        let evt: any;
        try {
          evt = JSON.parse(trimmed);
        } catch {
          return;
        }

        if (evt?.type === "start") {
          persistMeta({ ...(evt.meta ?? {}), status: "RUNNING" });
          persistEvent(evt);
          return;
        }

        if (evt?.type === "step") {
          const index = Number(evt.index);
          const screenshotBase64 = typeof evt.screenshot_base64 === "string" ? evt.screenshot_base64 : null;
          const annotatedBase64 =
            typeof evt.annotated_screenshot_base64 === "string" ? evt.annotated_screenshot_base64 : null;
          const imageSizeAnalysis =
            evt && typeof evt.image_size_analysis === "object" && evt.image_size_analysis ? evt.image_size_analysis : null;
          const analysisFileFromEvt =
            imageSizeAnalysis && typeof (imageSizeAnalysis as any).analysis_file === "string"
              ? path.basename(String((imageSizeAnalysis as any).analysis_file))
              : null;
          const issuesFileFromEvt =
            imageSizeAnalysis && typeof (imageSizeAnalysis as any).issues_file === "string"
              ? path.basename(String((imageSizeAnalysis as any).issues_file))
              : null;
          let screenshotFile: string | null = null;
          let annotatedFile: string | null = null;
          let imageSizeFile: string | null = null;
          let imageIssuesFile: string | null = null;

          if (screenshotBase64 && Number.isFinite(index) && index > 0) {
            const name = `step-${String(index).padStart(4, "0")}.png`;
            const outPath = path.join(filesDir, name);
            try {
              writeFileSync(outPath, Buffer.from(screenshotBase64, "base64"));
              screenshotFile = name;
            } catch {}
          }

          if (annotatedBase64 && Number.isFinite(index) && index > 0) {
            const name = `step-${String(index).padStart(4, "0")}.annotated.png`;
            const outPath = path.join(filesDir, name);
            try {
              writeFileSync(outPath, Buffer.from(annotatedBase64, "base64"));
              annotatedFile = name;
            } catch {}
          }

          if (imageSizeAnalysis && Number.isFinite(index) && index > 0) {
            const defaultName = `step-${String(index).padStart(4, "0")}.image_size.json`;
            const name = analysisFileFromEvt || defaultName;
            const outPath = path.join(filesDir, name);
            try {
              if (!analysisFileFromEvt || !existsSync(outPath)) {
                const analysisObj = { ...(imageSizeAnalysis as any) } as Record<string, unknown>;

                const issues =
                  Array.isArray((analysisObj as any).issues) ? ((analysisObj as any).issues as unknown[]) : null;
                if (issues) {
                  const issuesName = `step-${String(index).padStart(4, "0")}.image_issues.json`;
                  const issuesPath = path.join(filesDir, issuesName);
                  try {
                    writeFileSync(issuesPath, JSON.stringify(issues, null, 2));
                    imageIssuesFile = issuesName;
                    (analysisObj as any).issues_file = issuesName;
                    delete (analysisObj as any).issues;
                  } catch {}
                }

                if (typeof (analysisObj as any).annotated_screenshot_base64 === "string") {
                  delete (analysisObj as any).annotated_screenshot_base64;
                }

                writeFileSync(outPath, JSON.stringify(analysisObj, null, 2));
              }
              imageSizeFile = name;
            } catch {}
          }

          if (issuesFileFromEvt) {
            imageIssuesFile = issuesFileFromEvt;
          }

          const toSave = { ...evt } as Record<string, unknown>;
          if (screenshotFile) (toSave as any).screenshot_file = screenshotFile;
          if (annotatedFile) (toSave as any).annotated_screenshot_file = annotatedFile;
          if (imageSizeFile) (toSave as any).image_size_file = imageSizeFile;
          if (imageIssuesFile) (toSave as any).image_issues_file = imageIssuesFile;
          delete (toSave as any).screenshot_base64;
          delete (toSave as any).annotated_screenshot_base64;
          if (imageSizeFile) delete (toSave as any).image_size_analysis;

          persistEvent(toSave);

          const isManual = evt.status === "NEEDS_MANUAL" && Boolean(evt.finished);
          const metaStatus = String(meta.status ?? "");
          persistMeta(
            isManual
              ? {
                  status: "NEEDS_MANUAL",
                  manual_required: true,
                  steps: evt.index ?? null,
                  last_step_status: evt.status ?? null,
                  last_step_message: evt.message ?? null,
                  ended_at: new Date().toISOString(),
                }
              : {
                  // Keep `status=RUNNING` until `done` unless it was already terminal.
                  status:
                    metaStatus === "ABORTED" || metaStatus === "NEEDS_MANUAL"
                      ? metaStatus
                      : "RUNNING",
                  steps: evt.index ?? null,
                  last_step_status: evt.status ?? null,
                  last_step_message: evt.message ?? null,
                },
          );
          return;
        }

        if (evt?.type === "done") {
          persistEvent(evt);
          const manualRequired = Boolean(meta.manual_required);
          const metaStatus = String(meta.status ?? "");
          persistMeta({
            status:
              metaStatus === "ABORTED"
                ? "ABORTED"
                : manualRequired
                  ? "NEEDS_MANUAL"
                  : (evt.status ?? "DONE"),
            steps: evt.steps ?? null,
            message: evt.message ?? null,
            ended_at: new Date().toISOString(),
          });
          return;
        }

        persistEvent(evt);
      }

      child.stdout.on("data", (chunk: Buffer) => {
        controller.enqueue(new Uint8Array(chunk));
        textBuffer += decoder.decode(chunk, { stream: true });
        const parts = textBuffer.split("\n");
        textBuffer = parts.pop() ?? "";
        for (const line of parts) handleLine(line);
      });

      child.stderr.on("data", (chunk: Buffer) => {
        const msg = chunk.toString("utf-8").slice(0, 4000);
        const evt = { type: "stderr", ts: new Date().toISOString(), message: msg };
        persistEvent(evt);
        controller.enqueue(encoder.encode(JSON.stringify(evt) + "\n"));
      });

      child.on("close", () => {
        req.signal.removeEventListener("abort", abort);
        if (textBuffer.trim()) handleLine(textBuffer);
        try {
          eventsStream.end();
        } catch {}
        if (meta.status === "RUNNING") {
          persistMeta({ status: "EXITED", ended_at: new Date().toISOString() });
        }
        controller.close();
      });

      child.on("error", (err) => {
        persistEvent({ type: "error", ts: new Date().toISOString(), message: err.message });
        const metaStatus = String(meta.status ?? "");
        persistMeta({
          status: metaStatus === "ABORTED" ? "ABORTED" : "FAIL",
          message: err.message,
          ended_at: new Date().toISOString(),
        });
        controller.enqueue(
          encoder.encode(
            JSON.stringify({ type: "error", message: err.message }) + "\n",
          ),
        );
        controller.close();
      });
    },
  });

  return new Response(stream as unknown as BodyInit, {
    headers: {
      "content-type": "application/x-ndjson; charset=utf-8",
      "cache-control": "no-store",
    },
  });
}
