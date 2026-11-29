const STORAGE_KEY = "assistflow_tokens";

export function getStoredTokens() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

export function setStoredTokens(tokens) {
  if (!tokens) {
    localStorage.removeItem(STORAGE_KEY);
  } else {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(tokens));
  }
}

async function refreshAccessToken() {
  const tokens = getStoredTokens();
  if (!tokens?.refresh_token) return null;
  const resp = await fetch("/api/v1/auth/refresh", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ refresh_token: tokens.refresh_token }),
  });
  if (!resp.ok) {
    setStoredTokens(null);
    return null;
  }
  const next = await resp.json();
  setStoredTokens(next);
  return next.access_token;
}

export async function apiRequest(path, options = {}) {
  const tokens = getStoredTokens();
  const headers = {
    ...(options.body ? { "Content-Type": "application/json" } : {}),
    ...(options.headers || {}),
  };
  if (tokens?.access_token && !headers.Authorization) {
    headers.Authorization = `Bearer ${tokens.access_token}`;
  }

  let resp = await fetch(path, { ...options, headers });

  if (resp.status === 401 && tokens?.refresh_token && !options._retried) {
    const newAccess = await refreshAccessToken();
    if (newAccess) {
      headers.Authorization = `Bearer ${newAccess}`;
      resp = await fetch(path, { ...options, headers, _retried: true });
    }
  }

  if (!resp.ok) {
    let message = `Request failed (${resp.status})`;
    let code = `HTTP_${resp.status}`;
    try {
      const errData = await resp.json();
      if (errData?.error) {
        code = errData.error.code || code;
        message = errData.error.message || message;
      }
    } catch {
      // ignore non-JSON error
    }
    const err = new Error(message);
    err.code = code;
    err.status = resp.status;
    throw err;
  }

  if (resp.status === 204) return null;
  return resp.json();
}

export async function streamSuggestedReply(ticketId, { onChunk, onDone, onError }) {
  const tokens = getStoredTokens();
  try {
    const resp = await fetch(`/api/v1/tickets/${ticketId}/suggested-reply`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${tokens?.access_token || ""}`,
        Accept: "text/event-stream",
      },
    });
    if (!resp.ok) {
      let msg = `HTTP ${resp.status}`;
      try {
        const d = await resp.json();
        msg = d?.error?.message || msg;
      } catch {
        // ignore
      }
      throw new Error(msg);
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let currentEvent = "message";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() || "";

      for (const rawLine of lines) {
        const line = rawLine.trimEnd();
        if (!line) {
          currentEvent = "message";
          continue;
        }
        if (line.startsWith(":")) continue;
        if (line.startsWith("event:")) {
          currentEvent = line.slice(6).trim();
        } else if (line.startsWith("data:")) {
          const dataStr = line.slice(5).trim();
          if (currentEvent === "done") {
            try {
              onDone?.(JSON.parse(dataStr));
            } catch {
              onDone?.({});
            }
          } else {
            try {
              const parsed = JSON.parse(dataStr);
              onChunk?.(parsed.token ?? dataStr);
            } catch {
              onChunk?.(dataStr);
            }
          }
        }
      }
    }
  } catch (err) {
    onError?.(err);
  }
}

export function subscribeOrgEvents({ onEvent, onStatus }) {
  const controller = new AbortController();

  (async () => {
    while (!controller.signal.aborted) {
      const tokens = getStoredTokens();
      if (!tokens?.access_token) return;
      try {
        onStatus?.("connecting");
        const resp = await fetch("/api/v1/events/stream", {
          headers: { Authorization: `Bearer ${tokens.access_token}` },
          signal: controller.signal,
        });
        if (!resp.ok || !resp.body) {
          onStatus?.("error");
          await new Promise((r) => setTimeout(r, 3000));
          continue;
        }
        onStatus?.("live");
        const reader = resp.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        let eventName = "domain.event";

        while (!controller.signal.aborted) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const lines = buffer.split("\n");
          buffer = lines.pop() || "";

          for (const rawLine of lines) {
            const line = rawLine.trimEnd();
            if (!line) {
              eventName = "domain.event";
              continue;
            }
            if (line.startsWith(":")) continue;
            if (line.startsWith("event:")) {
              eventName = line.slice(6).trim();
            } else if (line.startsWith("data:")) {
              const raw = line.slice(5).trim();
              try {
                onEvent?.({ type: eventName, payload: JSON.parse(raw) });
              } catch {
                onEvent?.({ type: eventName, payload: { raw } });
              }
            }
          }
        }
      } catch (err) {
        if (controller.signal.aborted) return;
        onStatus?.("reconnecting");
        await new Promise((r) => setTimeout(r, 2500));
      }
    }
  })();

  return () => controller.abort();
}
