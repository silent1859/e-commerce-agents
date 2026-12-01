/**
 * App-level toast helpers built on top of sonner.
 *
 * Import { toast } for arbitrary toasts, or the named helpers for consistent
 * messaging across the app.
 */
export { toast } from "sonner";

import { toast } from "sonner";

// ─── Cart ────────────────────────────────────────────────────────────────────

export function toastCartAdded(productName: string) {
  toast.success("已加入购物车", { description: productName });
}

export function toastCartRemoved(productName: string) {
  toast("已从购物车移除", { description: productName });
}

export function toastCartUpdated() {
  toast.success("购物车已更新");
}

export function toastCouponApplied(code: string) {
  toast.success("已使用优惠券", { description: code });
}

export function toastCouponFailed(reason: string) {
  toast.error("优惠券未生效", { description: reason });
}

// ─── Orders ──────────────────────────────────────────────────────────────────

export function toastOrderPlaced(orderId: string) {
  toast.success("下单成功", {
    description: `订单编号：${orderId.slice(0, 8)} 已确认。`,
  });
}

export function toastOrderCancelled(orderId: string) {
  toast("订单已取消", {
    description: `订单编号：${orderId.slice(0, 8)} 已取消。`,
  });
}

export function toastOrderModified() {
  toast.success("订单已更新");
}

// ─── Returns ─────────────────────────────────────────────────────────────────

export function toastReturnInitiated(returnId: string) {
  toast.success("已发起退货", {
    description: `退货编号：${returnId.slice(0, 8)} 已创建，请在邮箱中查收退货标签。`,
  });
}

// ─── Auth / Account ──────────────────────────────────────────────────────────

export function toastProfileSaved() {
  toast.success("个人资料已保存");
}

export function toastAddressSaved() {
  toast.success("地址已保存");
}

// ─── Marketplace ─────────────────────────────────────────────────────────────

export function toastAccessRequested(agentName: string) {
  toast.success("已申请访问", {
    description: `您的访问申请： ${agentName} 正在等待管理员审批。`,
  });
}

export function toastAccessApproved(agentName: string) {
  toast.success("已批准访问", { description: agentName });
}

// ─── Generic ─────────────────────────────────────────────────────────────────

export function toastCopied(what: string) {
  toast(`${what} 已复制到剪贴板`);
}

export function toastError(message: string) {
  toast.error(message);
}
