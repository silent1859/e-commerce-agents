import {
  LayoutDashboard,
  MessageSquare,
  ShoppingBag,
  ShoppingCart,
  Package,
  User,
  BarChart3,
  Shield,
  Bot,
  CheckCircle,
  Activity,
  type LucideIcon,
} from "lucide-react";

export interface NavItem {
  label: string;
  href: string;
  icon: LucideIcon;
  adminOnly?: boolean;
  sellerOnly?: boolean;
  /** Shown for the cart count badge. */
  cartBadge?: boolean;
}

export interface NavGroup {
  label: string;
  items: NavItem[];
}

/**
 * Grouped navigation, shared by the sidebar and the command palette.
 * WorkGraph-influenced grouping (Workspace / Agents / …) adapted to shopping.
 */
export const NAV_GROUPS: NavGroup[] = [
  {
    label: "商城",
    items: [
      { label: "首页", href: "/home", icon: LayoutDashboard },
      { label: "智能对话", href: "/chat", icon: MessageSquare },
      { label: "智能体", href: "/agents", icon: Bot },
      { label: "商品", href: "/products", icon: ShoppingBag },
      { label: "购物车", href: "/cart", icon: ShoppingCart, cartBadge: true },
      { label: "订单", href: "/orders", icon: Package },
      { label: "执行记录", href: "/runs", icon: Activity },
    ],
  },
  {
    label: "账户",
    items: [
      { label: "个人资料", href: "/profile", icon: User },
      { label: "卖家中心", href: "/seller", icon: BarChart3, sellerOnly: true },
    ],
  },
  {
    label: "管理中心",
    items: [
      { label: "概览", href: "/admin", icon: Shield, adminOnly: true },
      { label: "审批", href: "/admin/approvals", icon: CheckCircle, adminOnly: true },
      { label: "用量", href: "/admin/usage", icon: BarChart3, adminOnly: true },
    ],
  },
];

/** Filter nav by the current user's role flags. */
export function visibleGroups(opts: {
  isAdmin: boolean;
  isSeller: boolean;
}): NavGroup[] {
  return NAV_GROUPS.map((group) => ({
    ...group,
    items: group.items.filter((item) => {
      if (item.adminOnly) return opts.isAdmin;
      if (item.sellerOnly) return opts.isSeller;
      return true;
    }),
  })).filter((group) => group.items.length > 0);
}

/** A flat label for the current path, used by the top-bar breadcrumb. */
export function labelForPath(pathname: string): string {
  const flat = NAV_GROUPS.flatMap((g) => g.items);
  // Longest matching href wins (so /admin/usage beats /admin).
  const match = flat
    .filter((i) => pathname === i.href || pathname.startsWith(i.href + "/"))
    .sort((a, b) => b.href.length - a.href.length)[0];
  return match?.label ?? "首页";
}
