import { useCallback, useEffect, useRef, useState } from "react";
import "./DahriMascot.css";

export type DahriMascotState =
  | "idle"
  | "thinking"
  | "munching"
  | "question"
  | "happy"
  | "shield"
  | "scratch";

export interface DahriMascotProps {
  state?: DahriMascotState;
  size?: number;
  interactive?: boolean;
  enableIdleEasterEgg?: boolean;
  forceEnableIdleTimerForTest?: boolean;
  onEasterEgg?: () => void;
  label?: string;
  title?: string;
  className?: string;
  "data-testid"?: string;
}

const CARD_TRANSFORM: Partial<Record<DahriMascotState, string>> = {
  thinking: "translate(34 10.5) scale(0.76) translate(-36.5 -37)",
  munching: "translate(10 0) rotate(-6)",
  question: "rotate(7 36.5 37)",
  happy: "translate(0 -1.2)",
  shield: "translate(-2 0)",
};

const DEFAULT_INTERACTIVE_LABEL = "다리 마스코트 (누르면 머리를 긁적여요)";
const SCRATCH_DURATION_MS = 1400;
const IDLE_MIN_MS = 45_000;
const IDLE_SPAN_MS = 30_000;

const isTestEnv =
  (typeof process !== "undefined" && Boolean(process.env?.VITEST)) ||
  (import.meta as ImportMeta & { env?: { MODE?: string } }).env?.MODE === "test";

function readPrefersReducedMotion(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return false;
  }
  try {
    return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  } catch {
    return false;
  }
}

function usePrefersReducedMotion(): boolean {
  const [reduced, setReduced] = useState<boolean>(readPrefersReducedMotion);

  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
      return;
    }
    const mql = window.matchMedia("(prefers-reduced-motion: reduce)");
    setReduced(mql.matches);
    const onChange = (event: MediaQueryListEvent) => {
      setReduced(event.matches);
    };
    if (typeof mql.addEventListener === "function") {
      mql.addEventListener("change", onChange);
      return () => mql.removeEventListener("change", onChange);
    }
    if (typeof mql.addListener === "function") {
      mql.addListener(onChange);
      return () => mql.removeListener(onChange);
    }
    return undefined;
  }, []);

  return reduced;
}

function isBusyDiagnosticState(state: DahriMascotState): boolean {
  return state === "thinking" || state === "munching" || state === "question" || state === "shield";
}

export function DahriMascot({
  state = "idle",
  size = 24,
  interactive = false,
  enableIdleEasterEgg = false,
  forceEnableIdleTimerForTest = false,
  onEasterEgg,
  label,
  title,
  className,
  "data-testid": testId,
}: DahriMascotProps) {
  const reducedMotion = usePrefersReducedMotion();
  const [scratchActive, setScratchActive] = useState(false);
  const [scratchNonce, setScratchNonce] = useState(0);
  const scratchTimerRef = useRef<number | null>(null);
  const idleTimerRef = useRef<number | null>(null);
  const onEasterEggRef = useRef(onEasterEgg);
  onEasterEggRef.current = onEasterEgg;

  const busy = isBusyDiagnosticState(state);
  const effectiveState: DahriMascotState = busy
    ? state
    : scratchActive
      ? "scratch"
      : state;

  const clearScratchTimer = useCallback(() => {
    if (scratchTimerRef.current !== null) {
      window.clearTimeout(scratchTimerRef.current);
      scratchTimerRef.current = null;
    }
  }, []);

  const clearIdleTimer = useCallback(() => {
    if (idleTimerRef.current !== null) {
      window.clearTimeout(idleTimerRef.current);
      idleTimerRef.current = null;
    }
  }, []);

  const triggerScratch = useCallback(() => {
    if (isBusyDiagnosticState(state)) return;
    clearScratchTimer();
    onEasterEggRef.current?.();
    setScratchNonce((prev) => prev + 1);
    setScratchActive(true);
    scratchTimerRef.current = window.setTimeout(() => {
      scratchTimerRef.current = null;
      setScratchActive(false);
    }, SCRATCH_DURATION_MS);
  }, [state, clearScratchTimer]);

  // Active work and diagnostics always take precedence over a scratch.
  useEffect(() => {
    if (busy) {
      clearScratchTimer();
      setScratchActive(false);
    }
  }, [busy, clearScratchTimer]);

  // Cleanup scratch timeout on unmount
  useEffect(() => {
    return () => {
      clearScratchTimer();
    };
  }, [clearScratchTimer]);

  // Rare 45-75s idle head-scratch Easter egg (gated off in tests & reduced-motion & hidden tabs)
  const canScheduleIdle =
    enableIdleEasterEgg &&
    !reducedMotion &&
    (!isTestEnv || forceEnableIdleTimerForTest) &&
    (state === "idle" || state === "happy") &&
    !scratchActive;

  useEffect(() => {
    if (!canScheduleIdle) {
      clearIdleTimer();
      return;
    }

    const scheduleNext = () => {
      clearIdleTimer();
      if (typeof document !== "undefined" && document.hidden) return;
      const delay = IDLE_MIN_MS + Math.floor(Math.random() * IDLE_SPAN_MS);
      idleTimerRef.current = window.setTimeout(() => {
        idleTimerRef.current = null;
        if (typeof document !== "undefined" && document.hidden) return;
        triggerScratch();
      }, delay);
    };

    const onVisibilityChange = () => {
      if (document.hidden) {
        clearIdleTimer();
      } else {
        scheduleNext();
      }
    };

    scheduleNext();
    if (typeof document !== "undefined") {
      document.addEventListener("visibilitychange", onVisibilityChange);
    }

    return () => {
      clearIdleTimer();
      if (typeof document !== "undefined") {
        document.removeEventListener("visibilitychange", onVisibilityChange);
      }
    };
  }, [canScheduleIdle, clearIdleTimer, triggerScratch]);

  const animClass = !reducedMotion && effectiveState !== "question" && effectiveState !== "shield"
    ? `dahri-mascot--anim-${effectiveState}`
    : "";

  const rootClasses = [
    "dahri-mascot",
    interactive ? "dahri-mascot--interactive" : "",
    animClass,
    className ?? "",
  ]
    .filter(Boolean)
    .join(" ");

  const bodyTiltTransform =
    effectiveState === "question" ? "rotate(-4 32 42)" : undefined;

  const svgElement = (
    <svg
      className="dahri-mascot__svg"
      viewBox="0 0 64 64"
      width={size}
      height={size}
      fill="none"
      aria-hidden="true"
      focusable="false"
    >
      <g className="dahri-mascot__stage">
        {/* Shield protection ring */}
        {effectiveState === "shield" && (
          <circle
            cx="32"
            cy="37"
            r="25"
            fill="none"
            stroke="var(--shield)"
            strokeWidth="2.4"
            strokeOpacity="0.9"
          />
        )}

        {/* Thinking sparkles in y=2..17 headroom */}
        {effectiveState === "thinking" && (
          <g data-mascot-part="sparkles">
            <path
              className="dahri-mascot__sparkle-a"
              d="M16 5.5L17.2 8.8L20.5 10L17.2 11.2L16 14.5L14.8 11.2L11.5 10L14.8 8.8Z"
              fill="var(--mascot-card)"
            />
            <path
              className="dahri-mascot__sparkle-b"
              d="M52 5.2L53 7.9L55.7 8.9L53 9.9L52 12.6L51 9.9L48.3 8.9L51 7.9Z"
              fill="var(--accent)"
            />
          </g>
        )}

        {/* Subtle '?' pip for question state */}
        {effectiveState === "question" && (
          <g aria-hidden="true">
            <path
              d="M49.2 8.2C49.2 6.5 50.6 5.4 52.4 5.4C54.1 5.4 55.4 6.5 55.4 8C55.4 9.2 54.6 9.9 53.5 10.5C52.7 10.9 52.3 11.4 52.3 12.2"
              stroke="var(--mascot-card)"
              strokeWidth="2.2"
              strokeLinecap="round"
            />
            <circle cx="52.3" cy="15.2" r="1.25" fill="var(--mascot-card)" />
          </g>
        )}

        {/* Hangul 'ㄷ' rounded body + 2 stubby feet (x=13..51, y=18..59) */}
        <g data-mascot-part="body" transform={bodyTiltTransform} fill="var(--accent)">
          <path d="M23 18H45.25A5.75 5.75 0 0 1 45.25 29.5H27A3 3 0 0 0 24 32.5V38A3 3 0 0 0 27 41H45.75A5.25 5.25 0 0 1 45.75 51.5H23C16.5 51.5 13 47.4 13 41V28.5C13 22.1 16.5 18 23 18Z" />
          <rect x="20" y="50" width="8" height="9" rx="4" />
          <rect x="37" y="50" width="8" height="9" rx="4" />
        </g>

        {/* Eyes inside the top bar */}
        <g
          data-mascot-part="eyes"
          className="dahri-mascot__eyes"
          transform={bodyTiltTransform}
        >
          {effectiveState === "happy" ? (
            <>
              <path
                d="M33.8 25.4Q36.5 21.8 39.2 25.4"
                stroke="var(--accent-ink)"
                strokeWidth="2.2"
                strokeLinecap="round"
                fill="none"
              />
              <path
                d="M41.8 25.4Q44.5 21.8 47.2 25.4"
                stroke="var(--accent-ink)"
                strokeWidth="2.2"
                strokeLinecap="round"
                fill="none"
              />
            </>
          ) : effectiveState === "thinking" ? (
            <>
              <circle cx="36.5" cy="21.9" r="2.1" fill="var(--accent-ink)" />
              <circle cx="44.5" cy="21.9" r="2.1" fill="var(--accent-ink)" />
            </>
          ) : effectiveState === "munching" ? (
            <>
              <circle cx="37.5" cy="25.7" r="2.1" fill="var(--accent-ink)" />
              <circle cx="45.5" cy="25.7" r="2.1" fill="var(--accent-ink)" />
            </>
          ) : effectiveState === "question" ? (
            <>
              <circle cx="36.3" cy="23.9" r="2.35" fill="var(--accent-ink)" />
              <circle cx="44.7" cy="25.0" r="1.65" fill="var(--accent-ink)" />
            </>
          ) : effectiveState === "shield" ? (
            <>
              <ellipse cx="36.5" cy="24.6" rx="2.35" ry="1.65" fill="var(--accent-ink)" />
              <ellipse cx="44.5" cy="24.6" rx="2.35" ry="1.65" fill="var(--accent-ink)" />
            </>
          ) : effectiveState === "scratch" ? (
            <>
              <circle cx="36.5" cy="24.5" r="2.0" fill="var(--accent-ink)" />
              <circle cx="44.5" cy="24.5" r="2.0" fill="var(--accent-ink)" />
            </>
          ) : (
            <>
              <circle cx="36.5" cy="24.5" r="2.1" fill="var(--accent-ink)" />
              <circle cx="44.5" cy="24.5" r="2.1" fill="var(--accent-ink)" />
            </>
          )}
        </g>

        {/* Floating warm ochre document card */}
        <g
          data-mascot-part="doc-card"
          className="dahri-mascot__card"
          transform={
            (effectiveState === "thinking" || effectiveState === "munching") && !reducedMotion
              ? undefined
              : CARD_TRANSFORM[effectiveState]
          }
        >
          <rect
            x="29"
            y="30.4"
            width="14.5"
            height="9.6"
            rx="2.8"
            fill="var(--mascot-card)"
          />
          <line
            x1="32.2"
            y1="33.8"
            x2="40.2"
            y2="33.8"
            stroke="var(--accent-ink)"
            strokeOpacity="0.55"
            strokeWidth="1.4"
            strokeLinecap="round"
          />
          <line
            x1="32.2"
            y1="36.8"
            x2="38.2"
            y2="36.8"
            stroke="var(--accent-ink)"
            strokeOpacity="0.55"
            strokeWidth="1.4"
            strokeLinecap="round"
          />
        </g>

        {/* MapleStory Junior Yeti head-scratching arm over the 'ㄷ' roof */}
        {effectiveState === "scratch" && (
          <g
            key={scratchNonce}
            data-mascot-part="scratch-arm"
            className="dahri-mascot__arm"
          >
            <path
              d="M16.5 25.5C13.5 16.5 18.5 8.5 28.5 9.2C32.2 9.5 34.4 12.2 33.4 15.4"
              stroke="var(--accent)"
              strokeWidth="6.2"
              strokeLinecap="round"
              strokeLinejoin="round"
              fill="none"
            />
            <circle cx="33.4" cy="15.4" r="3.4" fill="var(--accent)" />
          </g>
        )}
      </g>
    </svg>
  );

  if (interactive) {
    return (
      <button
        type="button"
        className={rootClasses}
        onClick={triggerScratch}
        aria-label={label ?? DEFAULT_INTERACTIVE_LABEL}
        title={title}
        data-mascot-state={effectiveState}
        data-testid={testId}
      >
        {svgElement}
      </button>
    );
  }

  return (
    <span
      className={rootClasses}
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : "true"}
      title={title}
      data-mascot-state={effectiveState}
      data-testid={testId}
    >
      {svgElement}
    </span>
  );
}
