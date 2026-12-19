import type { Session } from "./types";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

let csrfToken: string | null = null;

/** Turn FastAPI's `detail` (a string, or a list of field problems) into one message. */
export function errorMessage(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item: { field?: string; problem?: string; loc?: unknown[]; msg?: string }) => {
        const field = item.field ?? item.loc?.at(-1) ?? "input";
        return `${field}: ${item.problem ?? item.msg ?? "invalid"}`;
      })
      .join("; ");
  }
  return "Something went wrong";
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, { ...init, credentials: "same-origin" });
  } catch {
    throw new ApiError(0, "Cannot reach the server");
  }
  if (response.status === 204) return undefined as T;
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = (body as { detail?: unknown } | null)?.detail;
    throw new ApiError(response.status, errorMessage(detail ?? `Server error ${response.status}`));
  }
  return body as T;
}

export const get = <T>(path: string): Promise<T> => request<T>(path);

export async function loadSession(): Promise<Session> {
  const session = await get<Session>("/auth/me");
  csrfToken = session.csrf_token;
  return session;
}

/** POST with the CSRF token that the session was issued with. */
export async function post<T>(path: string, body: unknown = {}): Promise<T> {
  if (!csrfToken) await loadSession();
  return request<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken ?? "" },
    body: JSON.stringify(body),
  });
}

export async function login(username: string, password: string): Promise<Session> {
  const session = await request<Session>("/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password }),
  });
  csrfToken = session.csrf_token;
  return session;
}

export async function logout(): Promise<void> {
  await post("/auth/logout");
  csrfToken = null;
}
