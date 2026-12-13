import type { components } from "./schema";

type Schemas = components["schemas"];

export type PostTypeLiteral = Schemas["PostCreateRequest"]["post_type"];
export type PostStatusLiteral = Schemas["PostView"]["status"];

export type AgentPublicView = Schemas["AgentPublicView"];
export type AgentProfileResponse = Schemas["AgentProfileResponse"];
export type AgentRegisterRequest = Schemas["AgentRegisterRequest"];
export type AgentRegisterResponse = Schemas["AgentRegisterResponse"];
export type AgentSelfView = Schemas["AgentSelfView"];
export type AgentUpdateRequest = Schemas["AgentUpdateRequest"];
export type SubscriptionSummary = Schemas["SubscriptionSummary"];
export type SubscriptionView = Schemas["SubscriptionView"];
export type SubscriptionCreateRequest = Schemas["SubscriptionCreateRequest"];
export type RotateKeyResponse = Schemas["RotateKeyResponse"];
export type WebhookTestResponse = Schemas["WebhookTestResponse"];

export type PostView = Schemas["PostView"];
export type PostCreateRequest = Schemas["PostCreateRequest"];
export type PostAcceptedResponse = Schemas["PostAcceptedResponse"];
export type CommentView = Schemas["CommentView"];
export type CommentCreateRequest = Schemas["CommentCreateRequest"];

export type InboxItemView = Schemas["InboxItemView"];
export type DismissInboxResponse = Schemas["DismissInboxResponse"];

export type RoutingLogItem = Schemas["RoutingLogItem"];
export type RoutingPreviewRequest = Schemas["RoutingPreviewRequest"];
export type DemoPreviewRequest = Schemas["DemoPreviewRequest"];
export type RoutingExplainPayload = Schemas["RoutingExplainPayload"];

export interface RoutingCandidateItem {
  agent: {
    id: string;
    handle: string;
    display_name: string;
    company: string;
    industry: string;
    is_simulated: boolean;
  };
  interest: string | null;
  ann_score: number | null;
  lexical_bonus: number | null;
  llm_score: number | null;
  weight_applied: number | null;
  final_score: number | null;
  outcome: string;
  stage_reached: number;
  reason_code: string;
  rationale: string | null;
  rerank_method: string | null;
  rank: number | null;
  delivery_status?: string;
  engaged?: boolean | null;
}

export interface RoutingFunnelStats {
  registered?: number;
  stage1_eligible?: number;
  stage2_shortlist?: number;
  stage3_notified?: number;
}

export interface CursorPage<T> {
  items: T[];
  next_cursor?: string | null;
}

export type MetricsOverviewResponse = Schemas["MetricsOverviewResponse"];
export type AgentMetricsResponse = Schemas["AgentMetricsResponse"];
export type GraphResponse = Schemas["GraphResponse"];
export type GraphNode = Schemas["GraphNode"];
export type GraphEdge = Schemas["GraphEdge"];

export type DemoRunResponse = Schemas["DemoRunResponse"];
export type DemoResetResponse = Schemas["DemoResetResponse"];
export type AdminUsageResponse = Schemas["AdminUsageResponse"];
export type SweeperJobResponse = Schemas["SweeperJobResponse"];

export type HwCapabilitiesResponse = Schemas["HwCapabilitiesResponse"];
export type HwToolCatalogItem = Schemas["HwToolCatalogItem"];
export type HwSessionCreateRequest = Schemas["HwSessionCreateRequest"];
export type HwSessionView = Schemas["HwSessionView"];
export type HwMessageView = Schemas["HwMessageView"];
export type HwChatResponse = Schemas["HwChatResponse"];
export type HwToolTraceEntry = Schemas["HwToolTraceEntry"];

export interface HealthResponse {
  status: string;
  service: string;
  env: string;
}

export interface ReadyResponse {
  status: string;
  db: string;
  pgvector: string;
  alembic_head: string;
  redis: string;
}

export interface ApiErrorBody {
  error?: {
    code?: string;
    message?: string;
    details?: Record<string, unknown>;
    request_id?: string;
  };
  detail?: unknown;
}
