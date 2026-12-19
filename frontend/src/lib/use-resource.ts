"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { ApiError, get } from "./api";

interface Loaded<T> {
  key: string;
  data: T | null;
  error: string | null;
}

/**
 * Load a GET endpoint. The previous data stays visible while a new request runs.
 * Signed-out users are sent to the login page. `pollMs` refreshes in the background.
 */
export function useResource<T>(path: string, pollMs?: number) {
  const router = useRouter();
  const [version, setVersion] = useState(0);
  const [loaded, setLoaded] = useState<Loaded<T>>({ key: "", data: null, error: null });
  const key = `${version} ${path}`;

  useEffect(() => {
    let active = true;
    get<T>(path).then(
      (data) => {
        if (active) setLoaded({ key, data, error: null });
      },
      (reason: unknown) => {
        if (!active) return;
        if (reason instanceof ApiError && reason.status === 401) router.replace("/login");
        const error = reason instanceof Error ? reason.message : "Something went wrong";
        setLoaded((previous) => ({ key, data: previous.data, error }));
      },
    );
    return () => {
      active = false;
    };
  }, [key, path, router]);

  const reload = useCallback(() => setVersion((v) => v + 1), []);

  useEffect(() => {
    if (!pollMs) return;
    const timer = setInterval(() => {
      if (!document.hidden) reload();
    }, pollMs);
    return () => clearInterval(timer);
  }, [pollMs, reload]);

  return { data: loaded.data, error: loaded.error, loading: loaded.key !== key, reload };
}
