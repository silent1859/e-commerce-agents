"use client";

import { useEffect, useState } from "react";
import { api, type CompareModeResult, type OrchestrationMode } from "@/lib/api";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Textarea } from "@/components/ui/textarea";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { OrchestrationGraph } from "@/components/chat/orchestration-graph";
import { Scale, Loader2 } from "lucide-react";
import { displayLabel } from "@/lib/locale";

interface ModeComparisonProps {
  /** Prefills the comparison prompt — typically whatever's in the composer. */
  initialPrompt?: string;
}

/**
 * The differentiator (plan Phase 1.6c): run one prompt through several
 * orchestration modes side by side — tool vs. handoff vs. a workflow
 * graph — and see the actual latency/step-count/answer difference, not
 * just read about it. Standalone from the chat conversation (POST
 * /api/orchestration/compare doesn't persist anything or touch history).
 */
export function ModeComparison({ initialPrompt = "" }: ModeComparisonProps) {
  const [open, setOpen] = useState(false);
  const [modes, setModes] = useState<OrchestrationMode[]>([]);
  const [prompt, setPrompt] = useState(initialPrompt);
  const [selected, setSelected] = useState<string[]>([]);
  const [running, setRunning] = useState(false);
  const [results, setResults] = useState<CompareModeResult[] | null>(null);
  const [runError, setRunError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    api
      .getOrchestrationModes()
      .then((data) => {
        setModes(data);
        setSelected((prev) => (prev.length > 0 ? prev : data.filter((m) => m.default).map((m) => m.name)));
      })
      .catch(() => setModes([]));
  }, [open]);

  useEffect(() => {
    if (open) setPrompt(initialPrompt);
  }, [open, initialPrompt]);

  function toggleMode(name: string) {
    setSelected((prev) => (prev.includes(name) ? prev.filter((m) => m !== name) : [...prev, name]));
  }

  async function runComparison() {
    if (!prompt.trim() || selected.length < 2) return;
    setRunning(true);
    setRunError(null);
    setResults(null);
    try {
      const res = await api.compareModes(prompt.trim(), selected);
      setResults(res.results);
    } catch (err) {
      setRunError(err instanceof Error ? err.message : "对比失败。");
    } finally {
      setRunning(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger
        render={
          <Button variant="outline" size="sm" title="对比同一问题在不同协作模式下的结果">
            <Scale className="mr-1.5 size-3.5" />
            对比
          </Button>
        }
      />
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-4xl">
        <DialogHeader>
          <DialogTitle>对比协作模式</DialogTitle>
        </DialogHeader>

        <div className="space-y-4 pt-2">
          <Textarea
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            placeholder="例如：现在适合买这副耳机吗？"
            rows={2}
          />

          <div className="flex flex-wrap gap-1.5">
            {modes.map((mode) => (
              <Badge
                key={mode.name}
                variant={selected.includes(mode.name) ? "default" : "outline"}
                className="cursor-pointer select-none"
                onClick={() => toggleMode(mode.name)}
              >
                {displayLabel(mode.label)}
              </Badge>
            ))}
          </div>

          <Button onClick={runComparison} disabled={running || !prompt.trim() || selected.length < 2}>
            {running && <Loader2 className="mr-2 size-4 animate-spin" />}
            开始对比{selected.length < 2 ? " （至少选择两种模式）" : ""}
          </Button>

          {runError && <p className="text-sm text-destructive">{displayLabel(runError)}</p>}

          {results && (
            <div className="grid gap-3 sm:grid-cols-2">
              {results.map((result) => (
                <Card key={result.mode} className={result.error ? "border-destructive/40" : undefined}>
                  <CardHeader>
                    <CardTitle className="flex items-center justify-between gap-2 text-sm">
                      <span>{displayLabel(result.label)}</span>
                      <Badge variant="secondary" className="text-[10px] font-normal">
                        {result.latency_ms}毫秒
                      </Badge>
                    </CardTitle>
                  </CardHeader>
                  <CardContent className="space-y-2 text-sm">
                    {result.error ? (
                      <p className="text-destructive">{result.error}</p>
                    ) : (
                      <>
                        <p className="whitespace-pre-wrap text-foreground/90">{result.text || "（暂无回答）"}</p>
                        <div className="flex flex-wrap items-center gap-1 text-[10px] text-muted-foreground">
                          <span>{result.step_count} 个步骤</span>
                          {result.agents_involved.map((agent) => (
                            <Badge key={agent} variant="outline" className="text-[10px] font-normal">
                              {displayLabel(agent)}
                            </Badge>
                          ))}
                        </div>
                        {result.graph_mermaid && (
                          <OrchestrationGraph mode={result.mode} doneNodeIds={result.agents_involved} />
                        )}
                      </>
                    )}
                  </CardContent>
                </Card>
              ))}
            </div>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
