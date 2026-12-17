import { useEffect, useRef, type CSSProperties, type KeyboardEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";

interface Props {
  titleId?: string;
  ariaLabel?: string;
  onClose: () => void;
  busy?: boolean;
  insightId?: string;
  size?: "sm" | "lg" | "custom";
  recipeDialog?: boolean;
  testId?: string;
  backdropTestId?: string;
  backdropClassName?: string;
  dialogClassName?: string;
  dialogStyle?: CSSProperties;
  onKeyDown?: (event: KeyboardEvent<HTMLDivElement>) => void;
  children: ReactNode;
}

const FOCUSABLE_SELECTOR = [
  'button:not(:disabled):not([tabindex="-1"])',
  'input:not(:disabled):not([tabindex="-1"])',
  'select:not(:disabled):not([tabindex="-1"])',
  'textarea:not(:disabled):not([tabindex="-1"])',
  'summary:not([tabindex="-1"])',
  '[href]:not([tabindex="-1"])',
  '[tabindex]:not([tabindex="-1"])',
].join(", ");

export function StewardDialog({
  titleId,
  ariaLabel,
  onClose,
  busy = false,
  insightId,
  size = "sm",
  recipeDialog = false,
  testId,
  backdropTestId,
  backdropClassName,
  dialogClassName,
  dialogStyle,
  onKeyDown,
  children,
}: Props) {
  const dialog = useRef<HTMLDivElement>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  const busyRef = useRef(busy);
  busyRef.current = busy;

  useEffect(() => {
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    dialog.current?.querySelector<HTMLElement>("[data-initial-focus]")?.focus();
    const shell = document.getElementById("root");
    const wasInert = shell?.inert;
    if (shell) shell.inert = true;
    return () => {
      if (shell) shell.inert = wasInert ?? false;
      if (opener?.isConnected && opener !== document.body) opener.focus();
      else if (insightId) document.getElementById(`steward-insight-${insightId}`)?.focus();
    };
  }, [insightId]);

  useEffect(() => {
    if (busy) dialog.current?.focus();
  }, [busy]);

  useEffect(() => {
    const handleWindowKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.key !== "Escape") return;
      if (event.isComposing || event.keyCode === 229) return;
      const modals = document.querySelectorAll('[role="dialog"][aria-modal="true"]');
      if (modals.length > 0 && modals[modals.length - 1] !== dialog.current) return;
      event.preventDefault();
      event.stopPropagation();
      if (!busyRef.current) onCloseRef.current();
    };
    window.addEventListener("keydown", handleWindowKeyDown, true);
    return () => window.removeEventListener("keydown", handleWindowKeyDown, true);
  }, []);

  const sizeClass =
    size === "lg"
      ? "w-full max-w-[840px] h-[min(660px,88vh)] overflow-hidden p-0 flex flex-col sm:flex-row"
      : size === "custom"
        ? ""
        : "w-full max-w-[536px] max-h-[86vh] overflow-y-auto p-5 space-y-4";

  return createPortal(
    <div
      data-testid={backdropTestId}
      className={
        backdropClassName ??
        "steward-dialog-backdrop fixed inset-0 z-50 grid place-items-center p-4"
      }
      onClick={(event) => {
        if (!busy && event.target === event.currentTarget) onClose();
      }}
    >
      <div
        ref={dialog}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-label={ariaLabel}
        aria-busy={busy}
        data-recipe-dialog={recipeDialog ? "" : undefined}
        data-testid={testId}
        tabIndex={-1}
        style={dialogStyle}
        className={`steward-dialog rounded-[12px] ${sizeClass} ${dialogClassName ?? ""}`}
        onKeyDown={(event) => {
          onKeyDown?.(event);
          event.stopPropagation();
          if (event.defaultPrevented) return;
          if (event.key === "Escape") {
            if (event.nativeEvent.isComposing || event.keyCode === 229) return;
            event.preventDefault();
            if (!busy) onClose();
            return;
          }
          if (event.key !== "Tab") return;
          const controls = Array.from(
            event.currentTarget.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR),
          );
          const first = controls[0];
          const last = controls.at(-1);
          if (!first || !last) {
            event.preventDefault();
            return;
          }
          if (
            event.shiftKey &&
            (document.activeElement === first || document.activeElement === dialog.current)
          ) {
            event.preventDefault();
            last.focus();
          } else if (!event.shiftKey && document.activeElement === last) {
            event.preventDefault();
            first.focus();
          }
        }}
      >
        {children}
      </div>
    </div>,
    document.body,
  );
}
