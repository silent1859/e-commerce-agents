/**
 * Demo scenario registry — the 8 scenarios from the README surfaced as
 * one-click launchers on the landing page, home dashboard, and Cmd-K palette.
 *
 * Each scenario deep-links into chat with the prompt prefilled so a recruiter
 * can run through the entire multi-agent flow in under a minute.
 */

import {
  Search,
  GitCompare,
  Package,
  RotateCcw,
  TrendingDown,
  Star,
  Warehouse,
  Shuffle,
  type LucideIcon,
} from "lucide-react";

export interface Scenario {
  id: string;
  label: string;
  /** One-line description of what this demonstrates. */
  description: string;
  /** Full prompt sent to chat. */
  prompt: string;
  /** Specialist agents this scenario exercises (display labels). */
  agents: string[];
  icon: LucideIcon;
  /**
   * Orchestration modes (OrchestrationMode.name) worth comparing for this
   * scenario — fed to mode-comparison.tsx. Only set on scenarios where two
   * modes handle the same request meaningfully differently (tool's serial
   * per-turn calls vs. a workflow's fan-out, or the middleware- vs.
   * in-workflow HITL gate); most scenarios don't have an interesting
   * comparison and leave this unset.
   */
  compareModes?: string[];
}

export const DEMO_SCENARIOS: Scenario[] = [
  {
    id: "product-search",
    label: "商品搜索",
    description: "通过语义和价格条件筛选商品目录",
    prompt: "帮我找 300 美元以下、降噪效果好的无线耳机",
    agents: ["商品发现"],
    icon: Search,
    compareModes: ["tool", "workflow:pre-purchase"],
  },
  {
    id: "comparison",
    label: "商品对比",
    description: "对比两件商品的规格、价格与评价",
    prompt: "比较 Sony WH-1000XM5 和 AirPods Max",
    agents: ["商品发现", "评价与情感"],
    icon: GitCompare,
  },
  {
    id: "order-tracking",
    label: "订单跟踪",
    description: "查询订单状态与物流位置",
    prompt: "我最近的订单到哪了？",
    agents: ["订单管理"],
    icon: Package,
  },
  {
    id: "return-flow",
    label: "退货流程",
    description: "检查退货资格并发起申请",
    prompt: "我想退掉最近的订单",
    agents: ["订单管理"],
    icon: RotateCcw,
    compareModes: ["tool", "workflow:return-replace"],
  },
  {
    id: "price-check",
    label: "价格分析",
    description: "查看近 30 天价格趋势，判断购买时机",
    prompt: "现在购买 Logitech MX Master 3S 划算吗？",
    agents: ["价格与优惠", "商品发现"],
    icon: TrendingDown,
  },
  {
    id: "review-analysis",
    label: "评价分析",
    description: "分析评价情感、话题并识别可疑评价",
    prompt: "大家如何评价 Dyson V15？",
    agents: ["评价与情感"],
    icon: Star,
  },
  {
    id: "stock-check",
    label: "库存与配送",
    description: "查询各地区仓库的实时库存",
    prompt: "Dyson V15 Detect 有货吗？",
    agents: ["库存与配送"],
    icon: Warehouse,
  },
  {
    id: "multi-intent",
    label: "多需求协作",
    description: "通过一次提问让多个专业智能体协作处理",
    prompt: "退掉我的夹克，再找一件 200 美元以下、更保暖的",
    agents: ["订单管理", "商品发现"],
    icon: Shuffle,
  },
];

/**
 * The first four scenarios as plain label/prompt pairs — used by the quick-
 * prompt chip row on the home dashboard (backward-compatible shape).
 */
export const QUICK_PROMPTS = DEMO_SCENARIOS.slice(0, 4).map(({ label, prompt }) => ({
  label,
  prompt,
}));

/** Build a chat deep-link that prefills the composer with a prompt. */
export function chatPromptHref(prompt: string): string {
  return `/chat?prompt=${encodeURIComponent(prompt)}`;
}

/** Build a public assistant deep-link (no auth required). */
export function shopAssistantHref(prompt: string): string {
  return `/shop/assistant?prompt=${encodeURIComponent(prompt)}`;
}
