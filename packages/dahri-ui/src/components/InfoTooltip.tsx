import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { Info } from "lucide-react";

export interface InfoTooltipProps {
  label: string;
  content: string;
  align?: "start" | "center" | "end";
  side?: "top" | "bottom";
  testId?: string;
}

const VIEWPORT_MARGIN = 12;
const GAP = 6;

export function InfoTooltip({
  label,
  content,
  align = "center",
  side = "top",
  testId,
}: InfoTooltipProps) {
  const tooltipId = useId();
  const wrapperRef = useRef<HTMLSpanElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const tooltipRef = useRef<HTMLSpanElement | null>(null);
  const pointerDownRef = useRef(false);

  const [hoverOpen, setHoverOpen] = useState(false);
  const [focusOpen, setFocusOpen] = useState(false);
  const [pinnedOpen, setPinnedOpen] = useState(false);
  const [pos, setPos] = useState<{ top: number; left: number }>({ top: 0, left: 12 });

  const open = hoverOpen || focusOpen || pinnedOpen;

  const closeAll = useCallback(() => {
    setHoverOpen(false);
    setFocusOpen(false);
    setPinnedOpen(false);
  }, []);

  const updatePosition = useCallback(() => {
    const trigger = triggerRef.current;
    const tip = tooltipRef.current;
    if (!trigger || !tip) return;

    const triggerRect = trigger.getBoundingClientRect();
    const tipRect = tip.getBoundingClientRect();
    const vw = typeof window !== "undefined" ? window.innerWidth : 960;
    const vh = typeof window !== "undefined" ? window.innerHeight : 800;

    const tipWidth = tipRect.width > 0 ? tipRect.width : 240;
    const tipHeight = tipRect.height > 0 ? tipRect.height : 56;

    let left: number;
    if (align === "start") {
      left = triggerRect.left;
    } else if (align === "end") {
      left = triggerRect.right - tipWidth;
    } else {
      left = triggerRect.left + triggerRect.width / 2 - tipWidth / 2;
    }

    // Auto-flip/clamp if overflowing right edge (e.g. 960px narrow window)
    if (left + tipWidth > vw - VIEWPORT_MARGIN) {
      left = triggerRect.right - tipWidth;
    }
    const maxLeft = Math.max(VIEWPORT_MARGIN, vw - tipWidth - VIEWPORT_MARGIN);
    left = Math.max(VIEWPORT_MARGIN, Math.min(left, maxLeft));

    let top =
      side === "bottom"
        ? triggerRect.bottom + GAP
        : triggerRect.top - tipHeight - GAP;

    if (side === "top" && top < VIEWPORT_MARGIN) {
      const flipped = triggerRect.bottom + GAP;
      if (flipped + tipHeight <= vh - VIEWPORT_MARGIN) {
        top = flipped;
      }
    } else if (side === "bottom" && top + tipHeight > vh - VIEWPORT_MARGIN) {
      const flipped = triggerRect.top - tipHeight - GAP;
      if (flipped >= VIEWPORT_MARGIN) {
        top = flipped;
      }
    }

    const maxTop = Math.max(VIEWPORT_MARGIN, vh - tipHeight - VIEWPORT_MARGIN);
    top = Math.max(VIEWPORT_MARGIN, Math.min(top, maxTop));

    setPos({ top, left });
  }, [align, side]);

  useLayoutEffect(() => {
    if (!open) return;
    updatePosition();
  }, [open, content, updatePosition]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        closeAll();
      }
    };
    const onPointerDown = (e: MouseEvent | PointerEvent) => {
      if (wrapperRef.current && !wrapperRef.current.contains(e.target as Node)) {
        closeAll();
      }
    };
    const onScrollOrResize = () => updatePosition();

    window.addEventListener("keydown", onKeyDown);
    document.addEventListener("pointerdown", onPointerDown);
    window.addEventListener("resize", onScrollOrResize);
    window.addEventListener("scroll", onScrollOrResize, true);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("pointerdown", onPointerDown);
      window.removeEventListener("resize", onScrollOrResize);
      window.removeEventListener("scroll", onScrollOrResize, true);
    };
  }, [open, closeAll, updatePosition]);

  return (
    <span
      ref={wrapperRef}
      className="relative inline-flex items-center align-middle"
      onMouseEnter={() => setHoverOpen(true)}
      onMouseLeave={() => setHoverOpen(false)}
    >
      <button
        ref={triggerRef}
        type="button"
        aria-label={label}
        aria-describedby={tooltipId}
        aria-expanded={open}
        data-testid={testId}
        onPointerDown={() => {
          pointerDownRef.current = true;
        }}
        onFocus={(e) => {
          let isFocusVisible = !pointerDownRef.current;
          try {
            if (e.currentTarget.matches(":focus-visible")) {
              isFocusVisible = true;
            }
          } catch {
            // jsdom fallback
          }
          if (isFocusVisible) {
            setFocusOpen(true);
          }
        }}
        onBlur={() => {
          pointerDownRef.current = false;
          setFocusOpen(false);
        }}
        onClick={(e) => {
          e.stopPropagation();
          pointerDownRef.current = false;
          if (pinnedOpen) {
            closeAll();
          } else {
            setPinnedOpen(true);
          }
        }}
        className="inline-flex items-center justify-center w-5 h-5 rounded-full transition-colors hover:bg-[var(--bg-hover)] focus-visible:outline-2 focus-visible:outline-offset-1"
        style={{
          color: open ? "var(--accent)" : "var(--ink-muted)",
          outlineColor: "var(--accent)",
        }}
      >
        <Info size={14} strokeWidth={1.75} aria-hidden="true" />
      </button>

      <span
        ref={tooltipRef}
        id={tooltipId}
        role="tooltip"
        hidden={!open}
        data-testid={testId ? `${testId}-content` : undefined}
        style={{
          position: "fixed",
          zIndex: 70,
          top: pos.top,
          left: pos.left,
          width: "max-content",
          maxWidth: "min(280px, calc(100vw - 24px))",
          padding: "8px 10px",
          borderRadius: "var(--radius-sm)",
          border: "1px solid var(--border-strong)",
          background: "var(--bg-panel)",
          boxShadow: "var(--shadow-popover)",
          color: "var(--ink-primary)",
          fontSize: "12px",
          lineHeight: 1.45,
          fontWeight: 400,
          whiteSpace: "normal",
          textAlign: "left",
          pointerEvents: open ? "auto" : "none",
        }}
      >
        {content}
      </span>
    </span>
  );
}
