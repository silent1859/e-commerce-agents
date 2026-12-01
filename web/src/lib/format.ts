export function formatPrice(price: number | null | undefined): string {
  if (price == null) return "$0.00";
  return new Intl.NumberFormat("zh-CN", { style: "currency", currency: "USD", currencyDisplay: "narrowSymbol" }).format(price);
}

export function formatDate(dateStr: string | null | undefined): string {
  if (!dateStr) return "";
  try {
    return new Date(dateStr).toLocaleDateString("zh-CN", { year: "numeric", month: "short", day: "numeric" });
  } catch { return dateStr; }
}

export function formatDateTime(dateStr: string | null | undefined): string {
  if (!dateStr) return "";
  try {
    return new Date(dateStr).toLocaleDateString("zh-CN", { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  } catch { return dateStr; }
}

export function formatNumber(n: number | null | undefined): string {
  if (n == null) return "0";
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}百万`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}千`;
  return n.toLocaleString();
}

export function formatDuration(ms: number | null | undefined): string {
  if (ms == null) return "0毫秒";
  if (ms < 1000) return `${Math.round(ms)}毫秒`;
  return `${(ms / 1000).toFixed(2)}秒`;
}
