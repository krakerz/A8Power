import { toaster, useQuickAccessVisible } from "@decky/api";
import { useCallback, useEffect, useRef, useState } from "react";
import { ClawState, getState, Reply } from "./api";

const POLL_MS = 3000;
const TOAST_COOLDOWN_MS = 3000;
let lastToast: { body: string; at: number } | null = null;

export function notify(body: string, ok = true) {
  const now = Date.now();
  if (lastToast && lastToast.body === body && now - lastToast.at < TOAST_COOLDOWN_MS) return;
  lastToast = { body, at: now };
  toaster.toast({ title: "A8Power", body, critical: !ok });
}

// Survives the panel being unmounted (Steam closes the QAM while a modal is open), so the tabs
// don't flash back to "Loading..." and lose their place on remount.
let lastState: ClawState | null = null;

export function useClawState() {
  const [state, setStateRaw] = useState<ClawState | null>(lastState);
  const setState = useCallback((next: ClawState) => {
    lastState = next;
    setStateRaw(next);
  }, []);
  const [error, setError] = useState<string | null>(null);
  const visible = useQuickAccessVisible();
  const busy = useRef(false);

  const refresh = useCallback(async () => {
    if (busy.current) return;
    const res = await getState();
    if (res.ok) {
      setState(res);
      setError(null);
    } else {
      setError(res.error);
    }
  }, [setState]);

  useEffect(() => {
    if (!visible) return;
    refresh();
    const id = setInterval(refresh, POLL_MS);
    return () => clearInterval(id);
  }, [visible, refresh]);

  /** Runs a mutating call, toasts the outcome and adopts the state it returns. */
  const run = useCallback(async (call: () => Promise<Reply>, success?: string) => {
    busy.current = true;
    try {
      const res = await call();
      if (res.ok) {
        setState(res.state);
        if (success) notify(success);
      } else {
        notify(res.error, false);
      }
      return res.ok;
    } catch (e) {
      notify(String(e), false);
      return false;
    } finally {
      busy.current = false;
    }
  }, [setState]);

  return { state, error, refresh, run };
}

export type Run = ReturnType<typeof useClawState>["run"];

const DEBOUNCE_MS = 500;

/** Local value for a slider, pushed to the backend once the user stops moving it. */
export function useDebouncedValue(remote: number, push: (v: number) => void) {
  const [local, setLocal] = useState(remote);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const dragging = useRef(false);
  useEffect(() => {
    if (!dragging.current) setLocal(remote);
  }, [remote]);
  useEffect(() => () => clearTimeout(timer.current), []);
  const change = (v: number) => {
    dragging.current = true;
    setLocal(v);
    clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      push(v);
      dragging.current = false;
    }, DEBOUNCE_MS);
  };
  return [local, change] as const;
}
