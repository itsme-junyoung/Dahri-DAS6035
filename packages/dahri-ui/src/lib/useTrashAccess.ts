import { useCallback, useEffect, useRef, useState } from "react";
import { dahriApi } from "./apiClient";
import { getBridge } from "./conversation";

// A new document (Quit & Reopen) has no focus event to rely on. Never use
// a cached grant or a successful drag as proof of access.
export function useTrashAccess(enabled: boolean) {
  const [access, setAccess] = useState<boolean | null>();
  const [openFailed, setOpenFailed] = useState(false);
  const revision = useRef(0);
  const bridge = getBridge();
  const open = useCallback(async () => {
    const opened = await bridge?.postMessage({ op: "openDiskSettings" }).catch(() => false);
    setOpenFailed(!opened);
  }, [bridge]);

  const check = useCallback(async () => {
    if (!enabled) return;
    const current = ++revision.current;
    const result = await dahriApi.getTrashAccess().catch(() => null);
    if (current === revision.current) setAccess(typeof result === "boolean" ? result : null);
  }, [enabled]);

  useEffect(() => {
    if (!enabled) {
      setAccess(undefined);
      setOpenFailed(false);
      return;
    }
    void check();
    window.addEventListener("focus", check);
    window.addEventListener("dahri-trash-access", check);
    return () => {
      ++revision.current;
      window.removeEventListener("focus", check);
      window.removeEventListener("dahri-trash-access", check);
    };
  }, [check, enabled]);

  const manual = access === false && (!bridge || openFailed);
  return { access, manual, check, open, bridge };
}
