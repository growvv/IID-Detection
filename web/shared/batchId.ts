export type ParsedBatchId = { id: string; ts: string };

// Batch dir can be either:
// - YYYYMMDD_HHMMSS
// - YYYYMMDD_HHMMSS-<suffix>
// - YYYYMMDD_HHMMSS_<suffix>
const BATCH_ID_RE = /^(\d{8}_\d{6})(?:[-_][a-zA-Z0-9._-]+)?$/;

export function parseBatchId(raw: unknown): ParsedBatchId | null {
  const v = String(raw ?? "").trim();
  if (!v) return null;
  const m = BATCH_ID_RE.exec(v);
  if (!m) return null;
  return { id: v, ts: m[1]! };
}

export function safeBatchId(raw: unknown): string | null {
  return parseBatchId(raw)?.id ?? null;
}

export function compareBatchIdsDesc(a: string, b: string) {
  const pa = parseBatchId(a);
  const pb = parseBatchId(b);
  const ta = pa?.ts ?? "";
  const tb = pb?.ts ?? "";
  if (tb !== ta) return tb.localeCompare(ta);
  return b.localeCompare(a);
}

