import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type CSSProperties,
  type ReactNode,
} from "react";

const STORAGE_KEY = "dahri-dev-mode";

export interface DevModeContextValue {
  devMode: boolean;
  setDevMode: (next: boolean) => void;
  toggleDevMode: () => void;
}

const DEFAULT_DEV_MODE_CONTEXT: DevModeContextValue = {
  devMode: false,
  setDevMode: () => {},
  toggleDevMode: () => {},
};

const DevModeContext = createContext<DevModeContextValue>(DEFAULT_DEV_MODE_CONTEXT);

function readStoredDevMode(): boolean {
  try {
    if (typeof localStorage === "undefined") {
      return false;
    }
    return localStorage.getItem(STORAGE_KEY) === "1";
  } catch {
    return false;
  }
}

function writeStoredDevMode(value: boolean): void {
  try {
    if (typeof localStorage === "undefined") {
      return;
    }
    localStorage.setItem(STORAGE_KEY, value ? "1" : "0");
  } catch {
    // Ignore storage access failures in restricted environments
  }
}

export interface DevModeProviderProps {
  children: ReactNode;
}

export function DevModeProvider({ children }: DevModeProviderProps) {
  const [devMode, setDevModeState] = useState<boolean>(() => readStoredDevMode());

  const setDevMode = useCallback((next: boolean) => {
    setDevModeState(next);
    writeStoredDevMode(next);
  }, []);

  const toggleDevMode = useCallback(() => {
    setDevModeState((prev) => {
      const next = !prev;
      writeStoredDevMode(next);
      return next;
    });
  }, []);

  const value = useMemo<DevModeContextValue>(
    () => ({ devMode, setDevMode, toggleDevMode }),
    [devMode, setDevMode, toggleDevMode],
  );

  return <DevModeContext.Provider value={value}>{children}</DevModeContext.Provider>;
}

export function useDevMode(): DevModeContextValue {
  return useContext(DevModeContext);
}

export interface DevDetailsProps {
  summary: ReactNode;
  testId?: string;
  summaryTestId?: string;
  className?: string;
  summaryClassName?: string;
  style?: CSSProperties;
  onToggle?: (open: boolean) => void;
  children: ReactNode;
}

export function DevDetails({
  summary,
  testId,
  summaryTestId,
  className,
  summaryClassName,
  style,
  onToggle,
  children,
}: DevDetailsProps) {
  const { devMode } = useDevMode();
  const [isOpen, setIsOpen] = useState(devMode);

  useEffect(() => {
    setIsOpen(devMode);
  }, [devMode]);

  return (
    <details
      open={isOpen}
      onToggle={(e) => {
        const nextOpen = e.currentTarget.open;
        setIsOpen(nextOpen);
        onToggle?.(nextOpen);
      }}
      data-testid={testId}
      className={className}
      style={style}
    >
      <summary data-testid={summaryTestId} className={summaryClassName}>
        {summary}
      </summary>
      {children}
    </details>
  );
}
