import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { MaintenancePanel } from "../components/storage/MaintenancePanel";
import { SystemStatusStrip } from "../components/storage/SystemStatusStrip";
import type { SystemStatusSnapshot } from "../lib/types";
import { DeviceChoices } from "../views/DeviceChoices";

vi.mock("../lib/apiClient", () => ({
  planOptimize: async () => ({ executable_actions: [], handoff_actions: [] }),
}));

const measured: SystemStatusSnapshot = {
  source: "swift", captured_at: "2026-12-15T06:17:53Z",
  health_score: 38, bottleneck_level: "urgent", bottleneck_summary_ko: "발열이 심해요.",
  thermal_state: "critical", memory_pressure: "normal", causal_summary_ko: "",
  cpu_percent: 48, p_core_count: 4, e_core_count: 4,
  memory_total_bytes: 16e9, memory_used_bytes: 8e9, memory_wired_bytes: 0,
  memory_compressed_bytes: 0, swap_used_bytes: 0, power_source: "ac",
  disk_total_bytes: 500e9, disk_free_bytes: 90e9, disk_purgeable_bytes: 0,
  local_snapshot_count: 0, trash_approx_bytes: 0, trash_approx_complete: false,
  zombie_count: 0, zombie_parents_complete: true, launch_agents_complete: true,
};

function status(snapshot: SystemStatusSnapshot) {
  return <>
    <SystemStatusStrip snapshot={snapshot} activeTab="maintenance" onRefresh={vi.fn()} onOpenMaintenance={vi.fn()} />
    <MaintenancePanel snapshot={snapshot} onRefreshStatus={vi.fn()} />
  </>;
}

it("shows one measurement, one refresh and no cleanup advice for overheating", () => {
  const { container, rerender } = render(status(measured));
  expect(screen.getAllByText(/38점/)).toHaveLength(1);
  expect(screen.queryByText(/정리가 필요해요/)).toBeNull();
  expect(container.querySelector("time")).toHaveAttribute("datetime", measured.captured_at);
  expect(screen.getAllByRole("button", { name: /상태 다시/ })).toHaveLength(1);
  rerender(<SystemStatusStrip snapshot={measured} activeTab="overview" onRefresh={vi.fn()} onOpenMaintenance={vi.fn()} />);
  expect(screen.getByRole("button", { name: "Mac 상태 다시 확인" })).toBeEnabled();
});

it("never presents a fallback score or an undated measurement as healthy", () => {
  const calm = { ...measured, health_score: 100, bottleneck_level: "calm" as const, thermal_state: "nominal" as const };
  const { rerender } = render(status({ ...calm, source: "fallback" }));
  expect(screen.queryByText(/100점|메모리 여유 충분/)).toBeNull();
  expect(screen.getByRole("button", { name: "다시 확인" })).toBeEnabled();
  rerender(status({ ...calm, captured_at: "invalid" }));
  expect(screen.queryByText(/100점/)).toBeNull();
});

it("offers a retry without a healthy badge when a conversation has no measurement", () => {
  render(<DeviceChoices message={{ role: "assistant", text: "상태를 확인하지 못했어요.",
    reading: { metric: "status", next_step: "retry", space_intent: false, measured_at: measured.captured_at } }}
    composing={false} ask={vi.fn()} onOpenProposal={vi.fn()} settings={vi.fn()} files={vi.fn()} search={vi.fn()} />);
  expect(screen.queryByText("쾌적해요")).toBeNull();
  expect(screen.getByRole("button", { name: "다시 측정" })).toBeEnabled();
});

it("keeps follow-up actions without echoing the score and diagnosis in a second card", () => {
  render(<DeviceChoices message={{ role: "assistant", text: "Mac 상태 점수는 38점이에요. 발열이 심해요.",
    reading: { metric: "status", next_step: "maintenance", space_intent: false, measured_at: measured.captured_at,
      health_score: 38, bottleneck_level: "urgent", bottleneck_summary_ko: "발열이 심해요." } }}
    composing={false} ask={vi.fn()} onOpenProposal={vi.fn()} settings={vi.fn()} files={vi.fn()} search={vi.fn()} />);
  expect(screen.queryByText(/38점|발열이 심해요/)).toBeNull();
  expect(screen.getByRole("button", { name: "다시 측정" })).toBeEnabled();
});

it("distinguishes missing CPU alerts from a measured empty list", () => {
  const { rerender } = render(status(measured));
  expect(screen.getByTestId("status-strip-cpu-alerts")).toHaveTextContent("확인 불가");
  expect(screen.queryByText(/지속적으로 CPU를 많이 쓰는 앱이 없어요/)).toBeNull();
  rerender(status({ ...measured, process_alerts: [] }));
  expect(screen.getByTestId("status-strip-cpu-alerts")).toHaveTextContent("0건");
});

it("separates measured memory usage from available headroom and omits invalid values", () => {
  const high = { ...measured, memory_used_bytes: 15 * 2 ** 30, memory_total_bytes: 16 * 2 ** 30 };
  const { container, rerender } = render(status(high));
  const strip = screen.getByRole("region", { name: "Mac 상태 요약" });
  expect(strip).toHaveTextContent("메모리 사용량");
  expect(strip).toHaveTextContent("15.0 GiB / 16.0 GiB");
  expect(strip).toHaveTextContent("여유 충분");
  expect(container).not.toHaveTextContent("메모리 압력");
  const details = screen.getByRole("region", { name: "메모리 사용량과 스왑" });
  expect(details).toHaveTextContent("15.0 GiB / 16.0 GiB");
  rerender(status({ ...high, memory_used_bytes: 17 * 2 ** 30, memory_pressure: "critical" }));
  expect(strip).toHaveTextContent("미확인");
  expect(strip).toHaveTextContent("여유 거의 없음");
  expect(details).toHaveTextContent("미확인");
  rerender(status({ ...high, memory_used_bytes: 0 }));
  expect(strip).toHaveTextContent("0 B / 16.0 GiB");
});

it("shows the measurement but no all-clear message on a quiet Mac", () => {
  render(status({
    ...measured, health_score: 96, bottleneck_level: "calm", thermal_state: "nominal",
    bottleneck_summary_ko: "지금 Mac 상태가 전반적으로 쾌적해요.", process_alerts: [],
  }));
  expect(screen.getByText("96점")).toBeInTheDocument();
  expect(screen.queryByText(/쾌적해요|주의가 필요한 앱이나|지속적으로 CPU를 많이 쓰는 앱이 없어요/)).toBeNull();
});
