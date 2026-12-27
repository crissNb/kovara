import { useEffect } from "react";

/** Calls back when agents or editors change notes. Hidden pages catch up when shown again. */
export function useVaultChanges(onChange: () => Promise<void>) {
  useEffect(() => {
    let source: EventSource | null = null;
    let retry: ReturnType<typeof setTimeout> | undefined;

    const connect = (missedSome: boolean) => {
      clearTimeout(retry);
      source?.close();
      source = new EventSource("/api/events");
      source.addEventListener("change", () => void onChange());
      source.onopen = () => {
        if (missedSome) void onChange();
        missedSome = true; // the browser connects again by itself after an interruption
      };
      source.onerror = () => {
        if (source?.readyState === EventSource.CLOSED && !document.hidden) {
          void onChange(); // joins the session of a restarted server
          retry = setTimeout(() => connect(true), 5000);
        }
      };
    };

    const onVisibility = () => {
      if (document.hidden) {
        clearTimeout(retry);
        source?.close();
        source = null;
      } else if (!source) {
        connect(true);
      }
    };

    if (!document.hidden) connect(false);
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      clearTimeout(retry);
      source?.close();
    };
  }, [onChange]);
}
