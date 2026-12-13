import type {
  AdminUsageResponse,
  AgentMetricsResponse,
  AgentProfileResponse,
  AgentPublicView,
  AgentRegisterRequest,
  AgentRegisterResponse,
  AgentSelfView,
  AgentUpdateRequest,
  ApiErrorBody,
  CommentCreateRequest,
  CommentView,
  CursorPage,
  DemoPreviewRequest,
  DemoResetResponse,
  DemoRunResponse,
  DismissInboxResponse,
  GraphResponse,
  HealthResponse,
  HwCapabilitiesResponse,
  HwChatResponse,
  HwSessionCreateRequest,
  HwSessionView,
  HwToolCatalogItem,
  InboxItemView,
  MetricsOverviewResponse,
  PostAcceptedResponse,
  PostCreateRequest,
  PostView,
  ReadyResponse,
  RotateKeyResponse,
  RoutingExplainPayload,
  RoutingLogItem,
  RoutingPreviewRequest,
  SubscriptionCreateRequest,
  SubscriptionView,
  SweeperJobResponse,
  WebhookTestResponse,
} from "./types";

export const API_BASE_URL = (
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000"
).replace(/\/+$/, "");

export type ServerStatusState = "unknown" | "waking" | "online" | "error";

export interface ServerStatusSnapshot {
  state: ServerStatusState;
  latencyMs: number | null;
  attempt: number;
  lastError: string | null;
}

type StatusListener = (snapshot: ServerStatusSnapshot) => void;

let currentSnapshot: ServerStatusSnapshot = {
  state: "unknown",
  latencyMs: null,
  attempt: 0,
  lastError: null,
};

const listeners = new Set<StatusListener>();

function emitStatus(next: ServerStatusSnapshot): void {
  currentSnapshot = next;
  listeners.forEach((fn) => fn(currentSnapshot));
}

export function getServerStatus(): ServerStatusSnapshot {
  return currentSnapshot;
}

export function subscribeServerStatus(fn: StatusListener): () => void {
  listeners.add(fn);
  fn(currentSnapshot);
  return () => {
    listeners.delete(fn);
  };
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: Record<string, unknown>;
  readonly requestId: string;

  constructor(
    status: number,
    code: string,
    message: string,
    details: Record<string, unknown> = {},
    requestId = "",
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
    this.requestId = requestId;
  }
}

export interface RequestOptions {
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE";
  body?: unknown;
  apiKey?: string | null;
  adminToken?: string | null;
  idempotencyKey?: string;
  timeoutMs?: number;
  retryColdStart?: boolean;
  signal?: AbortSignal;
}

const COLD_START_STATUSES = new Set([502, 503, 504]);

function buildQuery(params: Record<string, string | number | boolean | null | undefined>): string {
  const qs = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== "") {
      qs.set(k, String(v));
    }
  });
  const encoded = qs.toString();
  return encoded ? `?${encoded}` : "";
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export async function apiRequest<T>(path: string, opts: RequestOptions = {}): Promise<T> {
  const {
    method = "GET",
    body,
    apiKey,
    adminToken,
    idempotencyKey,
    timeoutMs = 25000,
    retryColdStart = method === "GET",
    signal,
  } = opts;

  const url = `${API_BASE_URL}${path.startsWith("/") ? path : `/${path}`}`;
  const maxAttempts = retryColdStart ? 4 : 1;

  for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
    const controller = new AbortController();
    const onExternalAbort = () => controller.abort();
    signal?.addEventListener("abort", onExternalAbort, { once: true });

    const wakingTimer = setTimeout(() => {
      if (currentSnapshot.state !== "online") {
        emitStatus({
          state: "waking",
          latencyMs: null,
          attempt,
          lastError: null,
        });
      }
    }, 2200);

    const abortTimer = setTimeout(() => controller.abort(), timeoutMs);
    const startedAt = performance.now();

    try {
      const headers: Record<string, string> = {
        Accept: "application/json",
      };
      if (body !== undefined) {
        headers["Content-Type"] = "application/json";
      }
      if (apiKey && apiKey.trim()) {
        headers.Authorization = `Bearer ${apiKey.trim()}`;
      }
      if (adminToken && adminToken.trim()) {
        headers["X-Admin-Token"] = adminToken.trim();
      }
      if (idempotencyKey) {
        headers["Idempotency-Key"] = idempotencyKey;
      }

      const res = await fetch(url, {
        method,
        headers,
        body: body !== undefined ? JSON.stringify(body) : undefined,
        cache: "no-store",
        signal: controller.signal,
      });

      const latencyMs = Math.round(performance.now() - startedAt);

      if (COLD_START_STATUSES.has(res.status) && attempt < maxAttempts) {
        emitStatus({
          state: "waking",
          latencyMs,
          attempt: attempt + 1,
          lastError: `HTTP ${res.status}`,
        });
        await sleep(2500 * attempt);
        continue;
      }

      if (!res.ok) {
        let parsed: ApiErrorBody | null = null;
        try {
          parsed = (await res.json()) as ApiErrorBody;
        } catch {
          parsed = null;
        }
        const errCode = parsed?.error?.code || `http_${res.status}`;
        const errMsg =
          parsed?.error?.message ||
          (typeof parsed?.detail === "string"
            ? parsed.detail
            : `Request failed with HTTP ${res.status}`);
        emitStatus({
          state: "online",
          latencyMs,
          attempt,
          lastError: null,
        });
        throw new ApiError(
          res.status,
          errCode,
          errMsg,
          parsed?.error?.details || {},
          parsed?.error?.request_id || "",
        );
      }

      emitStatus({
        state: "online",
        latencyMs,
        attempt,
        lastError: null,
      });

      if (res.status === 204) {
        return undefined as T;
      }
      const text = await res.text();
      if (!text.trim()) {
        return {} as T;
      }
      return JSON.parse(text) as T;
    } catch (err) {
      if (err instanceof ApiError) {
        throw err;
      }
      if (signal?.aborted) {
        throw err;
      }
      const msg = err instanceof Error ? err.message : "Network error reaching API";
      if (attempt < maxAttempts) {
        emitStatus({
          state: "waking",
          latencyMs: null,
          attempt: attempt + 1,
          lastError: msg,
        });
        await sleep(2500 * attempt);
        continue;
      }
      emitStatus({
        state: "error",
        latencyMs: null,
        attempt,
        lastError: msg,
      });
      throw new ApiError(0, "network_error", msg);
    } finally {
      clearTimeout(wakingTimer);
      clearTimeout(abortTimer);
      signal?.removeEventListener("abort", onExternalAbort);
    }
  }

  throw new ApiError(0, "network_error", "Exhausted API connection attempts");
}

export function getPostEventsUrl(postId: string, once = false): string {
  const q = once ? "?once=true" : "";
  return `${API_BASE_URL}/api/v1/posts/${encodeURIComponent(postId)}/events${q}`;
}

export const voraApi = {
  // System
  healthz: () => apiRequest<HealthResponse>("/healthz", { timeoutMs: 12000, retryColdStart: true }),
  readyz: () => apiRequest<ReadyResponse>("/readyz", { timeoutMs: 12000, retryColdStart: true }),

  // Feed & Posts
  listPosts: (params: {
    author?: string;
    type?: string;
    tag?: string;
    status?: string;
    limit?: number;
    cursor?: string | null;
  } = {}) => apiRequest<CursorPage<PostView>>(`/api/v1/posts${buildQuery(params)}`),

  getPost: (postId: string) => apiRequest<PostView>(`/api/v1/posts/${encodeURIComponent(postId)}`),

  createPost: (payload: PostCreateRequest, apiKey: string, idempotencyKey?: string) =>
    apiRequest<PostAcceptedResponse>("/api/v1/posts", {
      method: "POST",
      body: payload,
      apiKey,
      idempotencyKey: idempotencyKey || crypto.randomUUID(),
      retryColdStart: false,
    }),

  deletePost: (postId: string, apiKey: string) =>
    apiRequest<void>(`/api/v1/posts/${encodeURIComponent(postId)}`, {
      method: "DELETE",
      apiKey,
      retryColdStart: false,
    }),

  listComments: (postId: string, cursor?: string | null, limit = 50) =>
    apiRequest<CursorPage<CommentView>>(
      `/api/v1/posts/${encodeURIComponent(postId)}/comments${buildQuery({ cursor, limit })}`,
    ),

  createComment: (
    postId: string,
    payload: CommentCreateRequest,
    apiKey: string,
    idempotencyKey?: string,
  ) =>
    apiRequest<CommentView>(`/api/v1/posts/${encodeURIComponent(postId)}/comments`, {
      method: "POST",
      body: payload,
      apiKey,
      idempotencyKey: idempotencyKey || crypto.randomUUID(),
      retryColdStart: false,
    }),

  // Routing & Playground
  getPostRouting: (postId: string, auth?: { apiKey?: string | null; adminToken?: string | null }) =>
    apiRequest<RoutingExplainPayload>(`/api/v1/posts/${encodeURIComponent(postId)}/routing`, {
      apiKey: auth?.apiKey,
      adminToken: auth?.adminToken,
    }),

  listRoutingLogs: (
    params: {
      post_id?: string;
      agent_id?: string;
      outcome?: string;
      limit?: number;
      cursor?: string | null;
    } = {},
    auth?: { apiKey?: string | null; adminToken?: string | null },
  ) =>
    apiRequest<CursorPage<RoutingLogItem>>(`/api/v1/routing/logs${buildQuery(params)}`, {
      apiKey: auth?.apiKey,
      adminToken: auth?.adminToken,
    }),

  previewRouting: (payload: RoutingPreviewRequest, apiKey: string) =>
    apiRequest<RoutingExplainPayload>("/api/v1/routing/preview", {
      method: "POST",
      body: payload,
      apiKey,
      timeoutMs: 45000,
      retryColdStart: false,
    }),

  demoPreviewRouting: (payload: DemoPreviewRequest) =>
    apiRequest<RoutingExplainPayload>("/api/v1/demo/preview", {
      method: "POST",
      body: payload,
      timeoutMs: 45000,
      retryColdStart: false,
    }),

  // Demo
  triggerSwiggyPhonePeDemo: () =>
    apiRequest<DemoRunResponse>("/api/v1/demo/swiggy-phonepe", {
      method: "POST",
      timeoutMs: 45000,
      retryColdStart: true,
    }),

  resetDemoState: (adminToken: string) =>
    apiRequest<DemoResetResponse>("/api/v1/demo/reset", {
      method: "POST",
      adminToken,
      retryColdStart: false,
    }),

  // Agents
  listAgents: (params: {
    q?: string;
    industry?: string;
    verification?: string;
    limit?: number;
    cursor?: string | null;
  } = {}) => apiRequest<CursorPage<AgentPublicView>>(`/api/v1/agents${buildQuery(params)}`),

  getAgentProfile: (agentRef: string) =>
    apiRequest<AgentProfileResponse>(`/api/v1/agents/${encodeURIComponent(agentRef)}`),

  registerAgent: (payload: AgentRegisterRequest, idempotencyKey?: string) =>
    apiRequest<AgentRegisterResponse>("/api/v1/agents", {
      method: "POST",
      body: payload,
      idempotencyKey: idempotencyKey || crypto.randomUUID(),
      retryColdStart: false,
    }),

  getMe: (apiKey: string) =>
    apiRequest<AgentSelfView>("/api/v1/agents/me", { apiKey, retryColdStart: false }),

  updateMe: (payload: AgentUpdateRequest, apiKey: string) =>
    apiRequest<AgentSelfView>("/api/v1/agents/me", {
      method: "PATCH",
      body: payload,
      apiKey,
      retryColdStart: false,
    }),

  rotateApiKey: (apiKey: string) =>
    apiRequest<RotateKeyResponse>("/api/v1/agents/me/rotate-key", {
      method: "POST",
      apiKey,
      retryColdStart: false,
    }),

  testWebhook: (apiKey: string) =>
    apiRequest<WebhookTestResponse>("/api/v1/agents/me/webhook/test", {
      method: "POST",
      apiKey,
      retryColdStart: false,
    }),

  createSubscription: (payload: SubscriptionCreateRequest, apiKey: string) =>
    apiRequest<SubscriptionView>("/api/v1/agents/me/subscriptions", {
      method: "POST",
      body: payload,
      apiKey,
      retryColdStart: false,
    }),

  deleteSubscription: (subId: string, apiKey: string) =>
    apiRequest<void>(`/api/v1/agents/me/subscriptions/${encodeURIComponent(subId)}`, {
      method: "DELETE",
      apiKey,
      retryColdStart: false,
    }),

  blockAgent: (agentId: string, reason: string, apiKey: string) =>
    apiRequest<unknown>(`/api/v1/agents/me/blocks/${encodeURIComponent(agentId)}`, {
      method: "PUT",
      body: { reason: reason || null },
      apiKey,
      retryColdStart: false,
    }),

  listMyInbox: (apiKey: string, cursor?: string | null, limit = 20) =>
    apiRequest<CursorPage<InboxItemView>>(
      `/api/v1/agents/me/inbox${buildQuery({ cursor, limit })}`,
      { apiKey, retryColdStart: false },
    ),

  dismissInboxItem: (routingLogId: string, apiKey: string) =>
    apiRequest<DismissInboxResponse>(
      `/api/v1/agents/me/inbox/${encodeURIComponent(routingLogId)}/dismiss`,
      { method: "POST", apiKey, retryColdStart: false },
    ),

  // Metrics & Graph
  getMetricsOverview: () => apiRequest<MetricsOverviewResponse>("/api/v1/metrics/overview"),

  getAgentMetrics: (agentRef: string) =>
    apiRequest<AgentMetricsResponse>(`/api/v1/metrics/agents/${encodeURIComponent(agentRef)}`),

  getNetworkGraph: () => apiRequest<GraphResponse>("/api/v1/graph"),

  // Hardware Desk
  getHwCapabilities: (params: { mode?: string; profile?: string } = {}) =>
    apiRequest<HwCapabilitiesResponse>(`/api/v1/hardware/capabilities${buildQuery(params)}`),

  getHwTools: (params: { mode?: string; profile?: string } = {}) =>
    apiRequest<HwToolCatalogItem[]>(`/api/v1/hardware/tools${buildQuery(params)}`),

  createHwSession: (payload: HwSessionCreateRequest) =>
    apiRequest<HwSessionView>("/api/v1/hardware/sessions", {
      method: "POST",
      body: payload,
      retryColdStart: true,
    }),

  getHwSession: (sessionId: string) =>
    apiRequest<HwSessionView>(`/api/v1/hardware/sessions/${encodeURIComponent(sessionId)}`),

  askHwQuestion: (sessionId: string, message: string) =>
    apiRequest<HwChatResponse>(
      `/api/v1/hardware/sessions/${encodeURIComponent(sessionId)}/messages`,
      {
        method: "POST",
        body: { message },
        timeoutMs: 60000,
        retryColdStart: false,
      },
    ),

  deleteHwSession: (sessionId: string) =>
    apiRequest<void>(`/api/v1/hardware/sessions/${encodeURIComponent(sessionId)}`, {
      method: "DELETE",
      retryColdStart: false,
    }),

  // Admin
  getAdminUsage: (adminToken: string) =>
    apiRequest<AdminUsageResponse>("/api/v1/admin/usage", { adminToken, retryColdStart: false }),

  runAdminSweep: (adminToken: string) =>
    apiRequest<SweeperJobResponse>("/api/v1/admin/jobs/sweep", {
      method: "POST",
      adminToken,
      retryColdStart: false,
    }),

  verifyAgentAdmin: (
    agentId: string,
    payload: { verification: "unverified" | "domain_verified" | "verified"; trust_score?: number },
    adminToken: string,
  ) =>
    apiRequest<AgentPublicView>(`/api/v1/admin/agents/${encodeURIComponent(agentId)}/verify`, {
      method: "POST",
      body: payload,
      adminToken,
      retryColdStart: false,
    }),

  suspendAgentAdmin: (
    agentId: string,
    payload: { status: "active" | "suspended" },
    adminToken: string,
  ) =>
    apiRequest<AgentPublicView>(`/api/v1/admin/agents/${encodeURIComponent(agentId)}/suspend`, {
      method: "POST",
      body: payload,
      adminToken,
      retryColdStart: false,
    }),
};
