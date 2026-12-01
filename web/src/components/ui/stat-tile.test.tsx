import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { StatTile } from "./stat-tile";

describe("StatTile", () => {
  it("renders label and value", () => {
    render(<StatTile label="有货" value={42} />);
    expect(screen.getByText("有货")).toBeInTheDocument();
    expect(screen.getByText("42")).toBeInTheDocument();
  });

  it("colors the value via tone", () => {
    render(<StatTile label="风险等级" value="高" tone="destructive" />);
    expect(screen.getByText("高").className).toContain("text-destructive");
  });

  it("has no tone color by default", () => {
    render(<StatTile label="评价" value={128} />);
    expect(screen.getByText("128").className).not.toContain("text-success");
    expect(screen.getByText("128").className).not.toContain("text-destructive");
  });

  it("renders an optional hint", () => {
    render(<StatTile label="情感倾向" value="积极" tone="success" hint="最近 30 天" />);
    expect(screen.getByText("最近 30 天")).toBeInTheDocument();
  });
});
