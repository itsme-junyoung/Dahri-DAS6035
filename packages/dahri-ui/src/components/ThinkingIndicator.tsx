import { DahriMascot } from "./DahriMascot";
import "./ThinkingIndicator.css";

export interface ThinkingIndicatorProps {
  className?: string;
}

export function ThinkingIndicator({ className }: ThinkingIndicatorProps) {
  const classes = ["chat-bubble", "thinking-indicator", className ?? ""].filter(Boolean).join(" ");

  return (
    <div
      className={classes}
      role="status"
      aria-live="polite"
      data-testid="thinking-indicator"
    >
      <DahriMascot size={22} state="thinking" interactive={false} />
      <span className="thinking-indicator__label">살펴보는 중…</span>
    </div>
  );
}
