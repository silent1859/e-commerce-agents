import { StatusBadge, type SemanticTone } from "@/components/ui/status-badge";
import { type LucideIcon, Package, Truck, CheckCircle, XCircle, RotateCcw, Clock, ShoppingCart } from "lucide-react";
import { displayLabel } from "@/lib/locale";

// Order-domain status -> the generic StatusBadge primitive (Phase 8.4 Stage
// 3) — this file now only owns the order-specific label/icon/tone mapping,
// not the tone->color logic itself, which lives once in ui/status-badge.tsx.
const STATUS_CONFIG: Record<string, { label: string; tone: SemanticTone; icon: LucideIcon }> = {
  placed: { label: "已下单", tone: "info", icon: ShoppingCart },
  confirmed: { label: "已确认", tone: "info", icon: Package },
  shipped: { label: "已发货", tone: "warning", icon: Truck },
  out_for_delivery: { label: "配送中", tone: "warning", icon: Truck },
  delivered: { label: "已送达", tone: "success", icon: CheckCircle },
  returned: { label: "已退货", tone: "warning", icon: RotateCcw },
  cancelled: { label: "已取消", tone: "destructive", icon: XCircle },
};

export function OrderStatusBadge({ status }: { status: string }) {
  const cfg = STATUS_CONFIG[status] || { label: status, tone: "neutral" as const, icon: Clock };
  return <StatusBadge label={displayLabel(cfg.label)} tone={cfg.tone} icon={cfg.icon} />;
}

export { STATUS_CONFIG };
