"use client";

import Link from "next/link";
import { motion, useReducedMotion } from "framer-motion";
import {
  Store,
  ShoppingBag,
  Package,
  BadgePercent,
  Star,
  Boxes,
  LifeBuoy,
  ArrowRight,
  Workflow,
  Database,
  Cpu,
  type LucideIcon,
} from "lucide-react";
import { buttonVariants } from "@/components/ui/button";
import { ThemeToggle } from "@/components/ui/theme-toggle";
import { pageEnter, listStagger, listItem, instant } from "@/lib/motion";
import { displayLabel } from "@/lib/locale";

const REPO_URL = "https://github.com/nitin27may/e-commerce-agents";
const SERIES_URL =
  "https://nitinksingh.com/posts/building-a-multi-agent-e-commerce-platform-the-complete-guide/";

interface AgentCard {
  name: string;
  blurb: string;
  icon: LucideIcon;
}

const AGENTS: AgentCard[] = [
  { name: "商品发现", blurb: "基于向量检索的商品搜索与推荐。", icon: ShoppingBag },
  { name: "订单管理", blurb: "覆盖下单、物流跟踪、取消和退货的完整流程。", icon: Package },
  { name: "价格与优惠", blurb: "实时优惠、优惠券与价格明细。", icon: BadgePercent },
  { name: "评价与情感", blurb: "汇总用户评价并分析情感倾向。", icon: Star },
  { name: "库存与配送", blurb: "查询库存、配送和物流状态。", icon: Boxes },
  { name: "客户支持", blurb: "处理咨询、转人工与账户问题。", icon: LifeBuoy },
];

const STACK = [
  "Microsoft Agent Framework",
  "A2A 协议",
  "Next.js 16",
  "PostgreSQL + pgvector",
  "OpenTelemetry → Aspire",
];

export function Landing() {
  const reduce = useReducedMotion();

  return (
    <div className="min-h-screen bg-gradient-to-br from-background via-background to-muted">
      {/* Nav */}
      <header className="mx-auto flex max-w-6xl items-center justify-between px-4 py-5 sm:px-6">
        <div className="flex items-center gap-2">
          <div className="flex size-8 items-center justify-center rounded-lg bg-primary">
            <Store className="size-4 text-primary-foreground" />
          </div>
          <span className="text-sm font-semibold tracking-tight">
            电商智能体平台
          </span>
        </div>
        <div className="flex items-center gap-2">
          <ThemeToggle />
          <Link href={REPO_URL} className={buttonVariants({ variant: "ghost", size: "sm" })}>
            <span className="hidden sm:inline">GitHub</span>
            <ArrowRight className="size-3.5" />
          </Link>
          <Link href="/login" className={buttonVariants({ size: "sm" })}>
            登录
          </Link>
        </div>
      </header>

      {/* Hero */}
      <motion.section
        variants={reduce ? instant : pageEnter}
        initial="hidden"
        animate="visible"
        className="mx-auto max-w-3xl px-4 pb-10 pt-14 text-center sm:px-6 sm:pt-20"
      >
        <span className="inline-flex items-center gap-1.5 rounded-full border bg-card px-3 py-1 text-xs font-medium text-muted-foreground">
          <Cpu className="size-3.5 text-primary" />
          六个专业智能体 · A2A 协作
        </span>
        <h1 className="mt-5 text-balance text-4xl font-bold tracking-tight sm:text-5xl">
          面向购物体验的{" "}
          <span className="text-primary">多智能体电商平台</span>
        </h1>
        <p className="mx-auto mt-4 max-w-xl text-pretty text-base text-muted-foreground sm:text-lg">
          商品、订单、优惠、评价、库存与客服，由专业智能体通过 A2A 协议协作处理。
        </p>
        <div className="mt-8 flex flex-wrap items-center justify-center gap-3">
          <Link href="/shop" className={buttonVariants({ size: "lg" })}>
            立即体验 <ArrowRight className="size-4" />
          </Link>
          <Link
            href={SERIES_URL}
            className={buttonVariants({ variant: "outline", size: "lg" })}
          >
            阅读系列文章
          </Link>
        </div>
        <div className="mt-8 flex flex-wrap items-center justify-center gap-2">
          {STACK.map((s) => (
            <span
              key={s}
              className="rounded-full border bg-card/60 px-2.5 py-1 text-xs text-muted-foreground"
            >
              {s}
            </span>
          ))}
        </div>
      </motion.section>

      {/* Architecture flow */}
      <section className="mx-auto max-w-5xl px-4 py-10 sm:px-6">
        <div className="grid items-stretch gap-3 sm:grid-cols-4">
          {[
            { label: "Next.js 前端", sub: "对话与商城", icon: Store },
            { label: "总调度", sub: "通过 A2A 分配任务", icon: Workflow },
            { label: "六个专业智能体", sub: "领域工具", icon: Cpu },
            { label: "PostgreSQL + Redis", sub: "向量检索与缓存", icon: Database },
          ].map((n, i) => (
            <div key={n.label} className="relative">
              <div className="flex h-full flex-col items-center rounded-xl bg-card p-4 text-center ring-1 ring-foreground/10">
                <n.icon className="size-5 text-primary" />
                <p className="mt-2 text-sm font-semibold">{displayLabel(n.label)}</p>
                <p className="text-xs text-muted-foreground">{n.sub}</p>
              </div>
              {i < 3 && (
                <ArrowRight className="absolute -right-2.5 top-1/2 hidden size-4 -translate-y-1/2 text-muted-foreground/50 sm:block" />
              )}
            </div>
          ))}
        </div>
      </section>

      {/* Agents grid */}
      <section className="mx-auto max-w-5xl px-4 py-10 sm:px-6">
        <h2 className="text-center text-xl font-bold tracking-tight">
          认识专业智能体
        </h2>
        <p className="mt-1 text-center text-sm text-muted-foreground">
          每个智能体独立运行，拥有专用工具和提示词。
        </p>
        <motion.div
          variants={reduce ? undefined : listStagger}
          initial={reduce ? undefined : "hidden"}
          animate={reduce ? undefined : "visible"}
          className="mt-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-3"
        >
          {AGENTS.map((a) => (
            <motion.div
              key={a.name}
              variants={reduce ? undefined : listItem}
              className="rounded-xl bg-card p-4 ring-1 ring-foreground/10"
            >
              <div className="flex size-9 items-center justify-center rounded-lg bg-primary/10">
                <a.icon className="size-4 text-primary" />
              </div>
              <p className="mt-3 text-sm font-semibold">{displayLabel(a.name)}</p>
              <p className="mt-1 text-sm text-muted-foreground">{a.blurb}</p>
            </motion.div>
          ))}
        </motion.div>
      </section>

      {/* CTA */}
      <section className="mx-auto max-w-3xl px-4 py-12 text-center sm:px-6">
        <div className="rounded-2xl bg-card p-8 ring-1 ring-foreground/10">
          <h2 className="text-xl font-bold tracking-tight">
            体验智能体协作
          </h2>
          <p className="mx-auto mt-2 max-w-md text-sm text-muted-foreground">
            使用演示账户登录，让购物助手为您查找商品、跟踪订单或使用优惠券。
          </p>
          <Link href="/shop" className={buttonVariants({ size: "lg", className: "mt-5" })}>
            启动演示 <ArrowRight className="size-4" />
          </Link>
        </div>
      </section>

      <footer className="mx-auto max-w-6xl px-4 py-8 text-center text-xs text-muted-foreground sm:px-6">
        AI 系列文章配套演示：{" "}
        <Link href="https://nitinksingh.com" className="text-primary hover:underline">
          nitinksingh.com
        </Link>
      </footer>
    </div>
  );
}
