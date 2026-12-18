import { createElement } from "react";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ThinkingIndicator } from "../components/ThinkingIndicator";
import { choiceLabelFor } from "../views/ConversationLog";
import type { CareItem } from "../lib/types";

const base = {
  id: "a",
  kind: "project",
  label: "DerivedData 외 1곳 빌드 캐시",
  title: "DerivedData 외 1곳의 빌드 캐시를 비울까요?",
  reason: "빌드 캐시 2개가 654.2 MiB를 차지해요.",
  action: "응, 비워 줘",
  details: ["DerivedData/TheJuso · 500.0 MiB"],
  scope_label: "DerivedData",
  can_auto: false,
  insight_id: null,
  count: 2,
  status: "done",
  message: "DerivedData 외 1곳의 빌드 캐시(654.2 MiB)를 비웠어요.",
  batch_id: "b-1",
  automatic: false,
  updated_at: "2026-12-15T00:00:00Z",
} as CareItem;

describe("T2 dialogue choice labels and ThinkingIndicator", () => {
  it("echoes exact user choice labels and never reverts to deprecated copy", () => {
    expect(choiceLabelFor({ ...base, kind: "project", status: "done" })).toBe("응, 비워 줘");
    expect(choiceLabelFor({ ...base, kind: "project", status: "skipped" })).toBe("아니, 그대로 둬");
    expect(choiceLabelFor({ ...base, kind: "installer", status: "done" })).toBe("응, 휴지통으로 옮겨");
  });

  it.skip("echoes screenshot and download organization choices", () => {
    expect(
      choiceLabelFor({ ...base, kind: "screenshots", naming_order: "keep", status: "done" }),
    ).toBe("응, 옮겨");
    expect(
      choiceLabelFor({ ...base, kind: "screenshots", naming_order: "first", status: "done" }),
    ).toBe("응, 이름 바꿔서 옮겨");
    expect(choiceLabelFor({ ...base, kind: "downloads", status: "skipped" })).toBe("아니, 그대로 둬");
  });

  it("uses one status label alongside the thinking mascot", () => {
    render(createElement(ThinkingIndicator));
    const indicator = screen.getByTestId("thinking-indicator");
    expect(indicator).toHaveAttribute("role", "status");
    expect(indicator).toHaveTextContent("살펴보는 중…");
    expect(indicator.querySelector('[data-mascot-state="thinking"]')).not.toBeNull();
  });
});
