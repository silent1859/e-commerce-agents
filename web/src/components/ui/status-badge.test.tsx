import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { CheckCircle } from "lucide-react";
import { StatusBadge } from "./status-badge";

describe("StatusBadge", () => {
  it("renders the label with the tone's token classes", () => {
    render(<StatusBadge label="有货" tone="success" />);
    const badge = screen.getByText("有货");
    expect(badge.className).toContain("text-success");
  });

  it.each([
    ["success", "text-success"],
    ["warning", "text-warning"],
    ["info", "text-info"],
    ["destructive", "text-destructive"],
    ["neutral", "text-muted-foreground"],
  ] as const)("tone=%s maps to %s", (tone, expectedClass) => {
    render(<StatusBadge label="状态" tone={tone} />);
    expect(screen.getByText("状态").className).toContain(expectedClass);
  });

  it("renders an optional icon", () => {
    const { container } = render(<StatusBadge label="已送达" tone="success" icon={CheckCircle} />);
    expect(container.querySelector("svg")).toBeInTheDocument();
  });
});
