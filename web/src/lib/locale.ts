import copy from "./ui-copy.zh.json";
import productCopy from "./product-copy.zh.json";

const labels: Record<string, string> = {
  "product-discovery": "商品发现", product_discovery: "商品发现",
  "order-management": "订单管理", order_management: "订单管理",
  "pricing-promotions": "价格与优惠", pricing_promotions: "价格与优惠",
  "review-sentiment": "评价与情感", review_sentiment: "评价与情感",
  "inventory-fulfillment": "库存与配送", inventory_fulfillment: "库存与配送",
  orchestrator: "总调度", product: "商品", order: "订单", pricing: "价格",
  review: "评价", inventory: "库存", moderator: "主持总结", quality: "质量分析",
  customer: "顾客", power_user: "高级用户", "power user": "高级用户", seller: "卖家", admin: "管理员",
  us: "美国", ca: "加利福尼亚州", "united states": "美国", "united states of america": "美国", all: "全部",
  bronze: "青铜会员", silver: "白银会员", gold: "黄金会员",
  placed: "已下单", created: "已创建", confirmed: "已确认", paid: "已支付", shipped: "已发货",
  out_for_delivery: "配送中", "out for delivery": "配送中", delivered: "已送达", returned: "已退货",
  cancelled: "已取消", canceled: "已取消", pending: "待处理", approved: "已批准", rejected: "已拒绝",
  denied: "已拒绝", executed: "已执行", completed: "已完成", resolved: "已处理", received: "已收到",
  initiated: "已发起", processing: "处理中", refunded: "已退款", refunding: "退款中", requested: "已申请",
  success: "成功", error: "失败", failed: "失败", running: "运行中", paused: "已暂停", blocked: "受阻",
  awaiting_approval: "等待审批", pending_approval: "等待审批", active: "启用", inactive: "停用",
  electronics: "电子产品", clothing: "服饰", home: "家居", sports: "运动户外", books: "图书",
  east: "东部", central: "中部", west: "西部", north: "北部", south: "南部",
  "east coast warehouse": "东海岸仓库", "central warehouse": "中部仓库", "west coast warehouse": "西海岸仓库",
  "east warehouse": "东部仓库", "west warehouse": "西部仓库",
  standard: "标准配送", express: "加急配送", overnight: "次日达", "free shipping": "免运费",
  original_payment: "原路退回", "original payment": "原路退回", store_credit: "账户余额", "store credit": "账户余额",
  percentage: "百分比折扣", fixed: "立减", fixed_amount: "立减", bundle: "组合优惠", bogo: "买赠", flash_sale: "限时抢购",
  positive: "积极", negative: "消极", neutral: "中性", mixed: "褒贬不一", low: "低", medium: "中", high: "高",
  improving: "上升", stable: "平稳", declining: "下降", insufficient_data: "数据不足",
  preferences: "偏好", preference: "偏好", purchase: "购买记录", purchase_history: "购买记录",
  shopping: "购物", personal: "个人信息", fact: "事实", feedback: "反馈", general: "通用信息",
  tool: "工具调度", handoff: "任务转交", "workflow:pre-purchase": "购前调研", "workflow:return-replace": "退换货流程",
  "group-chat": "多方讨论", "tool router": "工具调度", "tool router (langgraph)": "工具调度",
  "handoff mesh": "任务转交", "handoff (langgraph)": "任务转交",
  "pre-purchase research": "购前调研", "pre-purchase research (langgraph)": "购前调研",
  "pre-purchase research (fan-out/fan-in)": "购前调研", "return & replace": "退换货流程",
  "return & replace (langgraph + approval)": "退换货流程（含审批）",
  "return & replace (sequential + in-workflow hitl)": "退换货流程（含审批）",
  "group chat": "多方讨论", "group chat (langgraph)": "多方讨论",
  reviews: "评价分析", stock: "库存检查", shipping: "配送预估", price: "价格分析",
  check_eligibility: "检查退货资格", approval: "人工审批", initiate_return: "发起退货",
  search_replacements: "查找替换商品", apply_discount: "计算会员优惠", finalize: "汇总结果",
  search_products: "搜索商品", semantic_search: "语义搜索", get_product_details: "查询商品详情",
  compare_products: "比较商品", find_similar_products: "查找相似商品", get_trending_products: "查询热门商品",
  get_price_history: "查询历史价格", check_stock: "查询库存", get_user_profile: "查询用户资料",
  get_purchase_history: "查询购买记录", get_user_orders: "查询用户订单", get_order_details: "查询订单详情",
  get_order_tracking: "查询订单物流", cancel_order: "取消订单", modify_order: "修改订单",
  check_return_eligibility: "检查退货资格", process_refund: "处理退款", get_return_status: "查询退货进度",
  add_to_cart: "加入购物车", get_cart: "查询购物车", remove_from_cart: "移出购物车",
  update_cart_quantity: "修改商品数量", apply_coupon_to_cart: "使用优惠券", set_shipping_address: "设置收货地址",
  validate_coupon: "验证优惠券", optimize_cart: "优化购物车优惠", get_active_deals: "查询进行中的优惠",
  check_bundle_eligibility: "检查组合优惠", get_loyalty_tier: "查询会员等级",
  calculate_loyalty_discount: "计算会员折扣", get_loyalty_benefits: "查询会员权益",
  get_product_reviews: "查询商品评价", analyze_sentiment: "分析评价情感", get_sentiment_by_topic: "按话题分析评价",
  get_sentiment_trend: "查询评价趋势", detect_fake_reviews: "识别可疑评价", search_reviews: "搜索评价",
  draft_seller_response: "起草卖家回复", compare_product_reviews: "对比商品评价",
  get_warehouse_availability: "查询各仓库库存", get_restock_schedule: "查询补货计划",
  estimate_shipping: "预估配送", compare_carriers: "比较承运商", get_tracking_status: "查询物流状态",
  calculate_fulfillment_plan: "规划履约方案", place_backorder: "缺货预订",
  call_specialist_agent: "调用专业智能体", recall_memories: "读取偏好记忆", find_product_by_name: "按名称查找商品",
  verified: "已验证", unverifiable: "暂无法核验", price_mismatch: "价格不一致", not_found: "未找到",
  "invalid email or password": "邮箱或密码不正确", "invalid credentials": "邮箱或密码不正确",
  "email already registered": "该邮箱已注册", "email already exists": "该邮箱已注册",
  "not authenticated": "请先登录", "authentication required": "请先登录", unauthorized: "请先登录",
  forbidden: "无权执行此操作", "access denied": "无权访问", "user not found": "未找到该用户",
  "order not found": "未找到该订单", "product not found": "未找到该商品", "cart is empty": "购物车为空",
  "failed to fetch": "网络连接失败，请稍后重试。", "network error": "网络连接失败，请稍后重试。",
  "internal server error": "服务暂时出现问题，请稍后重试。", "too many requests": "请求过于频繁，请稍后重试。",
  "account is deactivated": "该账户已停用", "admin access required": "需要管理员权限", "seller access required": "需要卖家权限",
  "conversation not found": "未找到该会话", "agent not found": "未找到该智能体", "token expired": "登录已过期，请重新登录",
  ledger: "执行证据", db: "数据库", bare_id: "编号", amount: "金额", tracking: "物流", start: "开始", end: "结束",
};

const copyLookup = new Map(Object.entries({ ...copy, ...productCopy }).map(([key, value]) => [key.toLowerCase(), value]));

/** Translate display text only. API identifiers, filters and stored values stay unchanged. */
export function displayLabel(value: unknown): string {
  if (value == null) return "";
  const text = String(value);
  const key = text.trim().toLowerCase();
  return labels[key] ?? copyLookup.get(key) ?? text
    .replace(/business days?/gi, "个工作日")
    .replace(/\b(days?|hours?)\b/gi, (unit) => unit.toLowerCase().startsWith("day") ? "天" : "小时");
}

const modeDescriptions: Record<string, string> = {
  tool: "总调度按需调用专业智能体，结合工具结果逐步处理问题。",
  handoff: "将任务转交给合适的专业智能体处理。",
  "workflow:pre-purchase": "并行查询评价、库存和历史价格，再汇总配送与购买建议。",
  "workflow:return-replace": "依次检查退货资格、等待审批、发起退货并推荐替换商品。",
  "group-chat": "从价格和质量等角度讨论，再汇总建议。",
};

export function modeDescription(name: string): string {
  return modeDescriptions[name] ?? "专业智能体协作处理任务。";
}

export function localizeDiagram(source: string): string {
  return source.replace(/\b([A-Za-z_][\w-]*)(?:\[([^\]\n]*)\])?/g, (whole, id: string, caption?: string) => {
    if (/^(?:graph|flowchart|subgraph|end|classDef|class|style|linkStyle|direction|click|LR|TD|TB|RL|BT)$/.test(id)) return whole;
    const translated = displayLabel((caption ?? id).replace(/^"|"$/g, ""));
    return translated === (caption ?? id) ? whole : `${id}["${translated.replaceAll('"', "'")}"]`;
  });
}
