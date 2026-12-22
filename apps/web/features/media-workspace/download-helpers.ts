export type DownloadPlatform = "YouTube" | "Instagram" | "TikTok" | "Twitter/X" | "Link umum";

export type CandidateMeta = {
  url: string;
  type: string;
  label?: string;
  score?: number;
  size?: number;
  referer?: string | null;
};

export type MediaCandidate = {
  url: string;
  type: string;
  status: number;
};

const PLATFORM_HOSTS: Array<{ platform: Exclude<DownloadPlatform, "Link umum">; hosts: string[] }> = [
  { platform: "YouTube", hosts: ["youtube.com", "youtu.be"] },
  { platform: "Instagram", hosts: ["instagram.com"] },
  { platform: "TikTok", hosts: ["tiktok.com"] },
  { platform: "Twitter/X", hosts: ["twitter.com", "x.com"] },
];

function hostMatches(host: string, domain: string): boolean {
  return host === domain || host.endsWith("." + domain);
}

/**
 * Detects the best MyTools download platform from a pasted URL.
 * Returns null when the text is not yet a valid HTTP/HTTPS URL with a public-looking hostname.
 */
export function detectPlatformFromUrl(rawUrl: string): DownloadPlatform | null {
  const trimmed = rawUrl.trim();
  if (!trimmed || !/^https?:\/\//i.test(trimmed)) return null;

  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    return null;
  }

  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return null;
  const host = parsed.hostname.toLowerCase().replace(/^www\./, "");
  if (!host || host === "localhost" || host.endsWith(".localhost") || host.endsWith(".local")) {
    return null;
  }

  for (const entry of PLATFORM_HOSTS) {
    if (entry.hosts.some((domain) => hostMatches(host, domain))) {
      return entry.platform;
    }
  }

  // Require at least a dot in host (domain or IPv4) for generic public URLs
  if (!host.includes(".")) return null;
  return "Link umum";
}

export function formatBytes(bytes?: number): string {
  if (!bytes || !Number.isFinite(bytes) || bytes <= 0) return "";
  if (bytes >= 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${Math.round(bytes)} B`;
}

export function extractHostLabel(rawUrl: string): string {
  try {
    return new URL(rawUrl).hostname.toLowerCase().replace(/^www\./, "");
  } catch {
    return "";
  }
}

export function formatCandidateLabel(candidate: MediaCandidate, meta?: CandidateMeta): string {
  const parts: string[] = [];
  const baseLabel = meta?.label?.trim() || candidate.type?.trim() || "Sumber video";
  parts.push(baseLabel);
  const sizeLabel = formatBytes(meta?.size);
  if (sizeLabel) parts.push(sizeLabel);
  const host = extractHostLabel(candidate.url);
  if (host) parts.push(host);
  return parts.join(" · ");
}

export type ParsedBatchUrl = {
  url: string;
  platform: DownloadPlatform;
};

export type BatchParseSummary = {
  valid: ParsedBatchUrl[];
  invalid: string[];
  duplicates: number;
  byPlatform: Partial<Record<DownloadPlatform, number>>;
};

export const MAX_DOWNLOAD_BATCH = 20;

export function parseBatchDownloadUrls(rawText: string): BatchParseSummary {
  const valid: ParsedBatchUrl[] = [];
  const invalid: string[] = [];
  const seen = new Set<string>();
  const byPlatform: Partial<Record<DownloadPlatform, number>> = {};
  let duplicates = 0;

  for (const rawLine of rawText.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith("#")) continue;
    const platform = detectPlatformFromUrl(line);
    if (!platform) {
      invalid.push(line);
      continue;
    }
    if (seen.has(line)) {
      duplicates++;
      continue;
    }
    seen.add(line);
    valid.push({ url: line, platform });
    byPlatform[platform] = (byPlatform[platform] ?? 0) + 1;
  }

  return { valid, invalid, duplicates, byPlatform };
}
