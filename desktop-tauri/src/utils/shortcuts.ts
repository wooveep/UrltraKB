/**
 * Cross-platform keyboard shortcut formatting helpers.
 * Displays `⌘` on macOS and `Ctrl` on Linux / Windows.
 */

export function isMacPlatform(runtimeOs?: string | null): boolean {
  if (runtimeOs) {
    return runtimeOs.toLowerCase() === "macos" || runtimeOs.toLowerCase() === "darwin";
  }
  if (typeof navigator === "undefined") return false;
  const platform =
    (navigator as Navigator & { userAgentData?: { platform?: string } }).userAgentData?.platform ||
    navigator.platform ||
    navigator.userAgent ||
    "";
  return /mac|darwin|iphone|ipad/i.test(platform);
}

export function getModKeyLabel(runtimeOs?: string | null): "⌘" | "Ctrl" {
  return isMacPlatform(runtimeOs) ? "⌘" : "Ctrl";
}

export function formatModShortcut(key: string, runtimeOs?: string | null): string {
  const mod = getModKeyLabel(runtimeOs);
  return mod === "⌘" ? `⌘${key}` : `Ctrl+${key}`;
}

export function getModShortcutKeys(key: string, runtimeOs?: string | null): [string, string] {
  return [getModKeyLabel(runtimeOs), key];
}
