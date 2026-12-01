/**
 * Static metadata for every specialist agent and the orchestrator.
 * Single source of truth for the agents index, detail pages, and marketplace.
 */

import {
  Search,
  Package,
  Tag,
  Star,
  Warehouse,
  Network,
  type LucideIcon,
} from "lucide-react";

export interface AgentTool {
  name: string;
  description: string;
}

export interface AgentMeta {
  slug: string;
  /** Matches usage_logs.agent_name in the backend. */
  backendName: string;
  name: string;
  role: string;
  tagline: string;
  description: string;
  icon: LucideIcon;
  /** Tailwind text-color class for the accent (light + dark). */
  accentText: string;
  /** Tailwind bg-color class for icon backdrop (light + dark). */
  accentBg: string;
  tools: AgentTool[];
  examplePrompts: string[];
}

export const AGENTS: AgentMeta[] = [
  {
    slug: "product-discovery",
    backendName: "product-discovery",
    name: "商品发现",
    role: "搜索与推荐",
    tagline: "通过自然语言搜索、语义匹配和个性化推荐发现商品。",
    description:
      "商品发现智能体结合关键词筛选、向量检索和价格趋势理解您的需求，也可参考购买历史提供个性化推荐。",
    icon: Search,
    accentText: "text-cyan-600 dark:text-cyan-400",
    accentBg: "bg-cyan-50 dark:bg-cyan-950",
    tools: [
      { name: "search_products", description: "按类别、价格区间、评分等条件组合搜索商品。" },
      { name: "semantic_search", description: "通过向量相似度搜索，适合“冬天穿着暖和的东西”等模糊需求。" },
      { name: "get_product_details", description: "查询指定商品的完整规格、价格、库存及卖家信息。" },
      { name: "compare_products", description: "并排比较 2 至 3 件商品的属性。" },
      { name: "find_similar_products", description: "通过向量余弦相似度查找相似商品。" },
      { name: "get_trending_products", description: "按近期订单量查找热门商品，可按类别筛选。" },
      { name: "get_price_history", description: "查看近 30、60 或 90 天的均价、最低价、最高价和购买时机。" },
      { name: "check_stock", description: "查询各地区仓库的实时库存。" },
      { name: "get_user_profile", description: "查询当前用户的会员等级和账户资料，用于个性化服务。" },
      { name: "get_purchase_history", description: "参考近期订单，按过往兴趣推荐商品。" },
    ],
    examplePrompts: [
      "帮我找 200 美元以下、评价好的无线耳机",
      "推荐适合居家办公的舒适用品",
      "比较 Sony WH-1000XM5 和 Bose QC45",
      "DJI Mini 4 Pro 的价格趋势如何？",
      "看看本周热门电子产品",
    ],
  },
  {
    slug: "order-management",
    backendName: "order-management",
    name: "订单管理",
    role: "订单、退货与购物车",
    tagline: "覆盖物流跟踪、取消、退货、退款及购物车操作。",
    description:
      "订单管理智能体处理购买后的各类需求，包括订单查询、物流跟踪、未发货订单的取消与修改、退货退款，以及购物车、优惠券和收货地址管理。",
    icon: Package,
    accentText: "text-blue-600 dark:text-blue-400",
    accentBg: "bg-blue-50 dark:bg-blue-950",
    tools: [
      { name: "get_user_orders", description: "列出近期订单，可按已下单、已发货、已送达或已取消等状态筛选。" },
      { name: "get_order_details", description: "查询商品明细、价格、状态历史和收货地址。" },
      { name: "get_order_tracking", description: "查询指定订单的物流状态和承运位置。" },
      { name: "cancel_order", description: "取消仍处于已下单或已确认状态的订单。" },
      { name: "modify_order", description: "修改尚未发货订单的收货地址。" },
      { name: "check_return_eligibility", description: "根据退货政策和购买日期检查订单或商品是否可退。" },
      { name: "initiate_return", description: "发起退货并生成退货标签。" },
      { name: "process_refund", description: "收到退货后办理退款。" },
      { name: "get_return_status", description: "跟踪退货或退款进度。" },
      { name: "add_to_cart", description: "通过商品编号或名称将商品加入购物车。" },
      { name: "get_cart", description: "查看购物车数量、小计和已使用的优惠。" },
      { name: "remove_from_cart", description: "从购物车移除指定商品。" },
      { name: "update_cart_quantity", description: "修改购物车中商品的数量。" },
      { name: "apply_coupon_to_cart", description: "使用优惠码并重新计算购物车金额。" },
      { name: "set_shipping_address", description: "设置或更新购物车的收货地址。" },
    ],
    examplePrompts: [
      "我最近的订单到哪了？",
      "取消订单 #55e8400，我选错尺码了",
      "上周买的夹克可以退货吗？",
      "把两副 Sony 耳机加入购物车",
      "我现在的购物车里有什么？",
    ],
  },
  {
    slug: "pricing-promotions",
    backendName: "pricing-promotions",
    name: "价格与优惠",
    role: "优惠、优惠券与会员",
    tagline: "验证优惠券，优化购物车优惠，并查找会员与组合折扣。",
    description:
      "价格与优惠智能体验证优惠码、查找促销活动、检查组合优惠并计算会员折扣，还能比较适用的优惠组合，推荐最省钱的方案。",
    icon: Tag,
    accentText: "text-amber-600 dark:text-amber-400",
    accentBg: "bg-amber-50 dark:bg-amber-950",
    tools: [
      { name: "validate_coupon", description: "检查优惠券有效期、最低消费、使用次数和适用类别。" },
      { name: "optimize_cart", description: "比较可用优惠券、促销和会员折扣，给出最优组合。" },
      { name: "get_active_deals", description: "列出正在进行的促销和未过期的公开优惠券。" },
      { name: "check_bundle_eligibility", description: "检查指定商品组合是否满足活动条件。" },
      { name: "get_loyalty_tier", description: "查询青铜、白银或黄金会员等级及对应权益。" },
      { name: "calculate_loyalty_discount", description: "计算指定购物车金额的会员折扣。" },
      { name: "get_loyalty_benefits", description: "比较各会员等级的消费门槛、折扣、免运费及优先客服权益。" },
      { name: "get_price_history", description: "查看历史价格，判断当前优惠是否划算。" },
      { name: "get_purchase_history", description: "参考历史订单计算会员状态与可用奖励。" },
    ],
    examplePrompts: [
      "今天有什么可用优惠券？",
      "当前购物车最划算的优惠方案是什么？",
      "检查优惠券 SAVE20 是否有效",
      "我的会员等级是什么，有哪些权益？",
      "当前购物车符合哪些组合优惠？",
    ],
  },
  {
    slug: "review-sentiment",
    backendName: "review-sentiment",
    name: "评价与情感",
    role: "评价与情感分析",
    tagline: "分析评价情感、关注话题和变化趋势，并识别疑似虚假评价。",
    description:
      "评价与情感智能体按质量、性价比、设计和配送等话题分析用户反馈，跟踪情感变化并识别可疑评价。卖家也可用它起草评价回复。",
    icon: Star,
    accentText: "text-emerald-600 dark:text-emerald-400",
    accentBg: "bg-emerald-50 dark:bg-emerald-950",
    tools: [
      { name: "get_product_reviews", description: "分页查询评价，可按时间、参考价值或评分排序。" },
      { name: "analyze_sentiment", description: "汇总平均评分、评分分布和评价中的优缺点。" },
      { name: "get_sentiment_by_topic", description: "按质量、性价比、配送、设计和耐用性统计提及次数与平均评分。" },
      { name: "get_sentiment_trend", description: "查看每月平均评分，判断口碑变化。" },
      { name: "detect_fake_reviews", description: "结合已购验证、套话模式和异常评分识别可疑评价。" },
      { name: "search_reviews", description: "按关键词搜索评价标题与正文。" },
      { name: "draft_seller_response", description: "起草专业的卖家评价回复，需要卖家或管理员权限。" },
      { name: "compare_product_reviews", description: "对比不同商品的用户评价，辅助选购。" },
    ],
    examplePrompts: [
      "顾客如何评价 Sony WH-1000XM5？",
      "商品 X 有没有虚假评论？",
      "查看这个商品最近 6 个月的评论情感趋势",
      "评论者如何评价做工质量？",
      "比较 Sony 耳机与 Bose QC45 的评论",
    ],
  },
  {
    slug: "inventory-fulfillment",
    backendName: "inventory-fulfillment",
    name: "库存与配送",
    role: "库存、配送与物流",
    tagline: "查询实时库存，预估配送，比较承运商并规划履约。",
    description:
      "库存与配送智能体查询三个地区仓库的库存和配送方式，预估运费与送达时间，比较承运商并为多商品订单规划发货方案。",
    icon: Warehouse,
    accentText: "text-slate-600 dark:text-slate-300",
    accentBg: "bg-slate-100 dark:bg-slate-800",
    tools: [
      { name: "check_stock", description: "查询东部、中部和西部仓库的实时商品库存。" },
      { name: "get_warehouse_availability", description: "查看仓库库存和补货计划。" },
      { name: "get_restock_schedule", description: "查看各仓库预计补货日期与数量。" },
      { name: "estimate_shipping", description: "从最近的有货仓库预估运费和送达时间。" },
      { name: "compare_carriers", description: "比较标准、加急和次日达的价格与预计时效。" },
      { name: "get_tracking_status", description: "查询订单最新物流状态与承运位置。" },
      { name: "calculate_fulfillment_plan", description: "为多商品订单选择仓库分配方案并预估总运费。" },
      { name: "place_backorder", description: "仅对确实缺货的商品创建缺货预订。" },
    ],
    examplePrompts: [
      "DJI Mini 4 Pro 有货吗？",
      "配送到美国东海岸需要多久？",
      "比较我的订单使用标准配送与加急配送的区别",
      "Dyson V15 什么时候补货？",
      "将 3 件商品寄到西部地区，怎样最便宜？",
    ],
  },
  {
    slug: "orchestrator",
    backendName: "orchestrator",
    name: "总调度",
    role: "任务分配与协调",
    tagline: "通过 A2A 协议将请求分配给合适的专业智能体。",
    description:
      "总调度是每次对话的入口，负责理解意图、选择专业智能体并协调结果。调用专业服务时会传递用户身份与会话信息，以支持个性化的连续对话。",
    icon: Network,
    accentText: "text-primary",
    accentBg: "bg-primary/10",
    tools: [
      {
        name: "call_specialist_agent",
        description:
          "通过 A2A 接口将任务交给商品、订单、价格、评价或库存智能体，并传递用户身份、角色与会话信息。",
      },
    ],
    examplePrompts: [
      "帮我找 200 美元以下、评价好的无线耳机，并查询是否有货",
      "我的购物车有什么最佳优惠，多久能送达？",
      "查看预算范围内评分最高商品的评论",
    ],
  },
];

/** Look up an agent by slug. Returns undefined for unknown slugs. */
export function getAgent(slug: string): AgentMeta | undefined {
  return AGENTS.find((a) => a.slug === slug);
}
