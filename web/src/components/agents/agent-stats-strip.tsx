"use client";

import { Activity, Zap, Layers } from "lucide-react";
import { StatCard } from "@/components/ui/stat-card";

interface AgentStat {
  agent_name: string;
  request_count: number;
  avg_duration_ms: number;
  total_tokens: number;
}

interface AgentStatsStripProps {
  backendName: string;
  stats: AgentStat[] | null;
}

function formatDuration(ms: number): string {
  if (ms === 0) return "—";
  if (ms < 1000) return `${ms}毫秒`;
  return `${(ms / 1000).toFixed(1)}秒`;
}

function formatTokens(n: number): string {
  if (n === 0) return "—";
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}百万`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(0)}千`;
  return String(n);
}

export function AgentStatsStrip({ backendName, stats }: AgentStatsStripProps) {
  const row = stats?.find((s) => s.agent_name === backendName);

  const invocations = row?.request_count ?? 0;
  const avgMs = row?.avg_duration_ms ?? 0;
  const tokens = row?.total_tokens ?? 0;

  return (
    <section>
      <h2 className="mb-3 text-sm font-semibold text-foreground">
        最近 30 天
      </h2>
      <div className="grid gap-3 sm:grid-cols-3">
        <StatCard
          label="调用次数"
          value={invocations === 0 && stats !== null ? "0" : invocations === 0 ? "—" : invocations.toLocaleString()}
          icon={Activity}
          hint="次请求"
        />
        <StatCard
          label="平均响应时间"
          value={formatDuration(avgMs)}
          icon={Zap}
          hint="end-to-end"
        />
        <StatCard
          label="词元用量"
          value={formatTokens(tokens)}
          icon={Layers}
          hint="输入 + 输出"
        />
      </div>
    </section>
  );
}
