/**
 * Sanitize a raw folder or user-entered label into a valid portable UltraKB name
 * matching backend `KB_NAME_RE` (`[\w-]+` with Unicode/CJK letter support, no spaces/dots).
 */
export function sanitizeKbName(raw: string, fallback = "my-kb"): string {
  const cleaned = raw
    .trim()
    .replace(/[^\p{L}\p{N}_-]+/gu, "-")
    .replace(/-+/g, "-")
    .replace(/^-+|-+$/g, "");
  return cleaned || fallback;
}

/**
 * Infer a valid KB alias from a selected local filesystem directory path.
 */
export function inferKbNameFromPath(dirPath: string, fallback = "my-kb"): string {
  const leaf = dirPath.split(/[\\/]/).filter(Boolean).pop() ?? "";
  return sanitizeKbName(leaf, fallback);
}
