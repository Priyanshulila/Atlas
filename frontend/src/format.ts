const UNITS = ["B", "KiB", "MiB", "GiB", "TiB"];

export function formatBytes(value: number | null): string {
  if (value === null) return "–";
  let size = value;
  let unit = 0;
  while (size >= 1024 && unit < UNITS.length - 1) {
    size /= 1024;
    unit += 1;
  }
  return `${unit === 0 ? size : size.toFixed(size < 10 ? 1 : 0)} ${UNITS[unit]}`;
}

export function formatPercent(value: number | null): string {
  return value === null ? "–" : `${value.toFixed(1)}%`;
}

/** "12 MiB / 512 MiB", or just the used part when the container has no memory limit. */
export function formatMemory(used: number | null, limit: number | null): string {
  if (used === null) return "–";
  return limit && limit > 0 ? `${formatBytes(used)} / ${formatBytes(limit)}` : formatBytes(used);
}
