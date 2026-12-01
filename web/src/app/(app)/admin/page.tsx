"use client";

import { useState, useEffect, useCallback } from "react";
import { useRouter } from "next/navigation";
import { useAuth } from "@/lib/auth-context";
import { api } from "@/lib/api";
import { Separator } from "@/components/ui/separator";
import {
  Card,
  CardHeader,
  CardTitle,
  CardContent,
} from "@/components/ui/card";
import {
  Table,
  TableHeader,
  TableBody,
  TableHead,
  TableRow,
  TableCell,
} from "@/components/ui/table";
import {
  Activity,
  Zap,
  Bot,
  Clock,
  Loader2,
  ShieldAlert,
  LayoutDashboard,
} from "lucide-react";
import { displayLabel } from "@/lib/locale";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

interface AgentUsage {
  agent_id: string;
  agent_name: string;
  invocations: number;
  tokens_in: number;
  tokens_out: number;
  avg_duration_ms: number;
}

interface DailyTrend {
  date: string;
  invocations: number;
  tokens_in: number;
  tokens_out: number;
}

interface UsageStats {
  total_invocations: number;
  total_tokens_in: number;
  total_tokens_out: number;
  active_agents: number;
  pending_requests: number;
  avg_duration_ms: number;
  per_agent: AgentUsage[];
  daily_trend: DailyTrend[];
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function formatNumber(n: number | undefined | null): string {
  if (n == null) return "0";
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}百万`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}千`;
  return n.toLocaleString();
}

function formatDuration(ms: number | undefined | null): string {
  if (ms == null) return "0毫秒";
  if (ms < 1000) return `${Math.round(ms)}毫秒`;
  return `${(ms / 1000).toFixed(2)}秒`;
}

function formatDate(dateStr: string): string {
  try {
    return new Date(dateStr).toLocaleDateString("zh-CN", {
      month: "short",
      day: "numeric",
    });
  } catch {
    return dateStr;
  }
}

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

export default function AdminDashboardPage() {
  const router = useRouter();
  const { user, isAdmin, isLoading: authLoading } = useAuth();

  const [stats, setStats] = useState<UsageStats | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!authLoading && !user) {
      router.replace("/login");
    }
  }, [user, authLoading, router]);

  const loadStats = useCallback(async () => {
    try {
      setLoading(true);
      setError(null);
      const raw = await api.getUsageStats();
      // Map API response to frontend UsageStats shape
      const overall = raw.overall || {};
      setStats({
        total_invocations: overall.total_requests ?? 0,
        total_tokens_in: overall.total_tokens_in ?? 0,
        total_tokens_out: overall.total_tokens_out ?? 0,
        active_agents: raw.by_agent?.length ?? 0,
        pending_requests: overall.pending_requests ?? 0,
        avg_duration_ms: overall.avg_duration_ms ?? 0,
        per_agent: (raw.by_agent || []).map((a: Record<string, unknown>) => ({
          agent_id: a.agent_name,
          agent_name: a.agent_name as string,
          invocations: (a.request_count ?? 0) as number,
          tokens_in: (a.tokens_in ?? 0) as number,
          tokens_out: (a.tokens_out ?? 0) as number,
          avg_duration_ms: (a.avg_duration_ms ?? 0) as number,
        })),
        daily_trend: (raw.daily || []).map((d: Record<string, unknown>) => ({
          date: d.date as string,
          invocations: (d.request_count ?? 0) as number,
          tokens_in: (d.tokens_in ?? 0) as number,
          tokens_out: (d.tokens_out ?? 0) as number,
        })),
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载统计数据失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (user && isAdmin) loadStats();
  }, [user, isAdmin, loadStats]);

  if (authLoading) return null;

  // Access denied for non-admins
  if (!isAdmin) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background">
        <div className="text-center">
          <div className="mx-auto flex size-16 items-center justify-center rounded-full bg-destructive/10">
            <ShieldAlert className="size-8 text-destructive" />
          </div>
          <h2 className="mt-4 text-lg font-semibold text-foreground">
            无权访问
          </h2>
          <p className="mt-1 text-sm text-muted-foreground">
            您没有查看此页面的管理员权限。
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-background">
      {/* Header */}
      <div className="border-b border-border bg-card">
        <div className="mx-auto max-w-7xl px-4 py-8 sm:px-6 lg:px-8">
          <div className="flex items-center gap-3">
            <div className="flex size-10 items-center justify-center rounded-lg bg-primary">
              <LayoutDashboard className="size-5 text-primary-foreground" />
            </div>
            <div>
              <h1 className="text-2xl font-bold text-foreground">
                管理概览
              </h1>
              <p className="text-sm text-muted-foreground">
                平台概况与智能体使用统计
              </p>
            </div>
          </div>
        </div>
      </div>

      {/* Content */}
      <div className="mx-auto max-w-7xl px-4 py-8 sm:px-6 lg:px-8">
        {loading && (
          <div className="flex items-center justify-center py-20">
            <Loader2 className="size-6 animate-spin text-primary" />
            <span className="ml-2 text-sm text-muted-foreground">
              正在加载概览…
            </span>
          </div>
        )}

        {error && (
          <div className="rounded-lg border border-destructive/30 bg-destructive/10 px-4 py-3 text-sm text-destructive">
            {displayLabel(error)}
          </div>
        )}

        {!loading && !error && stats && (
          <div className="space-y-8">
            {/* Overview cards */}
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <Card>
                <CardHeader className="flex flex-row items-center justify-between pb-2">
                  <CardTitle className="text-sm font-medium text-muted-foreground">
                    总调用次数
                  </CardTitle>
                  <Activity className="size-4 text-primary" />
                </CardHeader>
                <CardContent>
                  <div className="text-2xl font-bold text-foreground">
                    {formatNumber(stats.total_invocations)}
                  </div>
                </CardContent>
              </Card>

              <Card>
                <CardHeader className="flex flex-row items-center justify-between pb-2">
                  <CardTitle className="text-sm font-medium text-muted-foreground">
                    总词元数
                  </CardTitle>
                  <Zap className="size-4 text-amber-500" />
                </CardHeader>
                <CardContent>
                  <div className="text-2xl font-bold text-foreground">
                    {formatNumber(stats.total_tokens_in + stats.total_tokens_out)}
                  </div>
                  <p className="mt-0.5 text-xs text-muted-foreground">
                    {formatNumber(stats.total_tokens_in)}  输入 /{" "}
                    {formatNumber(stats.total_tokens_out)}  输出
                  </p>
                </CardContent>
              </Card>

              <Card>
                <CardHeader className="flex flex-row items-center justify-between pb-2">
                  <CardTitle className="text-sm font-medium text-muted-foreground">
                    活跃智能体
                  </CardTitle>
                  <Bot className="size-4 text-sky-500" />
                </CardHeader>
                <CardContent>
                  <div className="text-2xl font-bold text-foreground">
                    {stats.active_agents}
                  </div>
                </CardContent>
              </Card>

              <Card>
                <CardHeader className="flex flex-row items-center justify-between pb-2">
                  <CardTitle className="text-sm font-medium text-muted-foreground">
                    待处理请求
                  </CardTitle>
                  <Clock className="size-4 text-orange-500" />
                </CardHeader>
                <CardContent>
                  <div className="text-2xl font-bold text-foreground">
                    {stats.pending_requests}
                  </div>
                </CardContent>
              </Card>
            </div>

            {/* Per-agent usage */}
            <div className="rounded-xl bg-card ring-1 ring-foreground/10">
              <div className="px-4 py-3">
                <h2 className="text-sm font-semibold text-muted-foreground">
                  各智能体使用情况
                </h2>
              </div>
              <Separator />
              {stats.per_agent.length === 0 ? (
                <div className="px-4 py-8 text-center text-sm text-muted-foreground">
                  暂无智能体使用数据。
                </div>
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow className="hover:bg-transparent">
                      <TableHead>智能体</TableHead>
                      <TableHead className="text-right">调用次数</TableHead>
                      <TableHead className="text-right">输入词元</TableHead>
                      <TableHead className="text-right">输出词元</TableHead>
                      <TableHead className="text-right">平均耗时</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {stats.per_agent.map((agent) => (
                      <TableRow key={agent.agent_id}>
                        <TableCell className="font-medium text-foreground">
                          {displayLabel(agent.agent_name)}
                        </TableCell>
                        <TableCell className="text-right">
                          {formatNumber(agent.invocations)}
                        </TableCell>
                        <TableCell className="text-right text-muted-foreground">
                          {formatNumber(agent.tokens_in)}
                        </TableCell>
                        <TableCell className="text-right text-muted-foreground">
                          {formatNumber(agent.tokens_out)}
                        </TableCell>
                        <TableCell className="text-right text-muted-foreground">
                          {formatDuration(agent.avg_duration_ms)}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </div>

            {/* 7-day trend */}
            <div className="rounded-xl bg-card ring-1 ring-foreground/10">
              <div className="px-4 py-3">
                <h2 className="text-sm font-semibold text-muted-foreground">
                  近 7 天趋势
                </h2>
              </div>
              <Separator />
              {stats.daily_trend.length === 0 ? (
                <div className="px-4 py-8 text-center text-sm text-muted-foreground">
                  暂无趋势数据。
                </div>
              ) : (
                <div className="divide-y divide-border">
                  {stats.daily_trend.map((day) => (
                    <div
                      key={day.date}
                      className="flex items-center justify-between px-4 py-3"
                    >
                      <span className="text-sm font-medium text-muted-foreground">
                        {formatDate(day.date)}
                      </span>
                      <div className="flex items-center gap-6 text-sm text-muted-foreground">
                        <span>
                          <span className="font-medium text-muted-foreground">
                            {formatNumber(day.invocations)}
                          </span>{" "}
                          次调用
                        </span>
                        <span>
                          <span className="font-medium text-muted-foreground">
                            {formatNumber(day.tokens_in + day.tokens_out)}
                          </span>{" "}
                          词元
                        </span>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
