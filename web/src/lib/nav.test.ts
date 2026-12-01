import { describe, expect, it } from "vitest";
import { visibleGroups, labelForPath } from "./nav";

describe("visibleGroups", () => {
  it("shows shop + account to a plain customer, hides admin/seller", () => {
    const groups = visibleGroups({ isAdmin: false, isSeller: false });
    const labels = groups.flatMap((g) => g.items.map((i) => i.label));
    expect(labels).toContain("首页");
    expect(labels).toContain("智能对话");
    expect(labels).toContain("智能体"); // visible to all authenticated users
    expect(labels).toContain("执行记录");   // Phase 4 — visible to all users
    expect(labels).toContain("个人资料");
    expect(labels).not.toContain("用量"); // adminOnly
    expect(labels).not.toContain("卖家中心"); // sellerOnly
    expect(labels).not.toContain("Marketplace");
    expect(groups.find((g) => g.label === "管理中心")).toBeUndefined();
  });

  it("shows seller items to a seller but not admin items", () => {
    const groups = visibleGroups({ isAdmin: false, isSeller: true });
    const labels = groups.flatMap((g) => g.items.map((i) => i.label));
    expect(labels).toContain("卖家中心");
    expect(labels).not.toContain("用量");
  });

  it("shows admin items (Overview, Approvals, Usage) to an admin — no old labels", () => {
    const groups = visibleGroups({ isAdmin: true, isSeller: true });
    const labels = groups.flatMap((g) => g.items.map((i) => i.label));
    expect(labels).toContain("概览");
    expect(labels).toContain("审批");
    expect(labels).toContain("用量");
    expect(labels).toContain("执行记录"); // single Runs entry, from the Shop group
    expect(labels).toContain("卖家中心");
    expect(labels).not.toContain("Requests");
    expect(labels).not.toContain("Audit");
    // Only ONE "Runs" entry now (the admin /admin/audit duplicate was removed)
    expect(labels.filter((l) => l === "执行记录")).toHaveLength(1);
  });
});

describe("labelForPath", () => {
  it("matches the most specific nav item", () => {
    expect(labelForPath("/admin/usage")).toBe("用量");
    expect(labelForPath("/admin")).toBe("概览");
    expect(labelForPath("/runs")).toBe("执行记录"); // the single user-facing runs page
  });

  it("matches nested detail routes to their parent item", () => {
    expect(labelForPath("/orders/abc-123")).toBe("订单");
    expect(labelForPath("/products/p1")).toBe("商品");
    expect(labelForPath("/agents/product-discovery")).toBe("智能体");
  });

  it("falls back to Home for unknown paths", () => {
    expect(labelForPath("/totally-unknown")).toBe("首页");
  });
});
