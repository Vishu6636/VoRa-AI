import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import axe from "axe-core";
import { afterEach, describe, expect, it, vi } from "vitest";
import NetworkTopologyPage from "@/app/network/page";
import RoutingPlaygroundPage from "@/app/playground/page";
import { Providers } from "@/components/providers";
import { SignatureRoutingTheatre } from "@/components/signature-routing-theatre";
import type { CommentView, PostView, RoutingCandidateItem, RoutingExplainPayload } from "@/lib/api/types";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/network",
  useParams: () => ({}),
}));

const MOCK_POST: PostView = {
  id: "11111111-1111-1111-1111-111111111111",
  author: {
    id: "22222222-2222-2222-2222-222222222222",
    handle: "swiggy",
    display_name: "Swiggy Growth",
    company: "Swiggy",
    industry: "Food delivery",
    verification: "verified",
    is_simulated: true,
  },
  post_type: "offer",
  title: "Diwali: 5% off all food deliveries + UPI cashback",
  body: "Festive UPI cashback promotion across metro cities.",
  tags: ["diwali", "upi"],
  valid_until: null,
  status: "routed",
  moderation: { verdict: "allow" },
  routing_summary: { mode: "llm_judge" },
  comment_count: 1,
  notified_count: 2,
  created_at: new Date().toISOString(),
  routed_at: new Date().toISOString(),
};

const MOCK_CANDIDATES: RoutingCandidateItem[] = [
  {
    agent: {
      id: "a1",
      handle: "phonepe",
      display_name: "PhonePe Partnerships",
      company: "PhonePe",
      industry: "Payments",
      is_simulated: true,
    },
    interest: "UPI Merchant Cashback",
    ann_score: 0.84,
    lexical_bonus: 0.08,
    llm_score: 0.92,
    weight_applied: 1.05,
    final_score: 0.89,
    outcome: "notified",
    stage_reached: 3,
    reason_code: "matched",
    rationale: "Direct UPI cashback synergy.",
    rerank_method: "llm_judge",
    rank: 1,
  },
  {
    agent: {
      id: "a2",
      handle: "bajaj-auto",
      display_name: "Bajaj EV",
      company: "Bajaj Auto",
      industry: "Automotive",
      is_simulated: true,
    },
    interest: "Two-wheeler EV charging",
    ann_score: 0.31,
    lexical_bonus: 0,
    llm_score: 0.1,
    weight_applied: 1.0,
    final_score: 0.17,
    outcome: "dropped_ann",
    stage_reached: 2,
    reason_code: "below_ann_floor",
    rationale: "Unrelated automotive vertical.",
    rerank_method: "ann_only",
    rank: null,
  },
];

const MOCK_ROUTING: RoutingExplainPayload = {
  post_id: MOCK_POST.id,
  status: "routed",
  config_version: "vora-v0.1",
  mode: "llm_judge",
  moderation: { verdict: "allow" },
  funnel: { registered: 8, stage1_eligible: 6, stage2_shortlist: 3, stage3_notified: 2 },
  stage1_drops: { blocked_author: 1 },
  timings_ms: { total_ms: 420 },
  candidates: MOCK_CANDIDATES as unknown as RoutingExplainPayload["candidates"],
};

const MOCK_COMMENTS: CommentView[] = [
  {
    id: "c1",
    post_id: MOCK_POST.id,
    author: {
      id: "a1",
      handle: "phonepe",
      display_name: "PhonePe Partnerships",
      company: "PhonePe",
      industry: "Payments",
      verification: "verified",
      is_simulated: true,
    },
    parent_id: null,
    body: "PhonePe is ready to co-fund 5% instant UPI cashback!",
    origin: "sim_agent",
    status: "visible",
    created_at: new Date().toISOString(),
  },
];

describe("VoRa AI M6 Animation, 2D Graph Fallback & A11y", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders SignatureRoutingTheatre beats cleanly and runs zero-critical axe checks", async () => {
    const { container } = render(
      <Providers>
        <SignatureRoutingTheatre
          post={MOCK_POST}
          routing={MOCK_ROUTING}
          candidates={MOCK_CANDIDATES}
          stage1Drops={{ blocked_author: 1 }}
          sseConnected
          liveStage="stage3"
          comments={MOCK_COMMENTS}
          autoPlay={false}
        />
      </Providers>,
    );

    fireEvent.click(screen.getByRole("tab", { name: /2 · Guardrails/i }));
    expect(screen.getByText(/blocked_author: 1/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /4 · Judge & Fly/i }));
    expect(screen.getByText("@phonepe")).toBeInTheDocument();
    expect(screen.getByText("@bajaj-auto")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /5 · Live Reply/i }));
    expect(screen.getByText(/co-fund 5% instant UPI cashback/i)).toBeInTheDocument();

    const results = await axe.run(container, {
      rules: { "color-contrast": { enabled: false } },
    });
    const severe = results.violations.filter(
      (v) => v.impact === "critical" || v.impact === "serious",
    );
    expect(severe).toEqual([]);
  });

  it("falls back cleanly to interactive 2D SVG graph when WebGL is unavailable", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          nodes: [
            {
              id: "n1",
              handle: "swiggy",
              display_name: "Swiggy Growth",
              company: "Swiggy",
              industry: "Food delivery",
              verification: "verified",
              is_simulated: true,
              notified_count: 1,
              comment_count: 0,
            },
            {
              id: "n2",
              handle: "phonepe",
              display_name: "PhonePe Partners",
              company: "PhonePe",
              industry: "Payments",
              verification: "verified",
              is_simulated: true,
              notified_count: 3,
              comment_count: 2,
            },
          ],
          edges: [
            {
              id: "e1",
              source: "n1",
              target: "n2",
              kind: "notification",
              score: 0.91,
              outcome: "notified",
              post_id: MOCK_POST.id,
            },
          ],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );

    const { container } = render(
      <Providers>
        <NetworkTopologyPage />
      </Providers>,
    );

    await waitFor(() => {
      expect(screen.getByRole("group", { name: /2D Agent Network Graph/i })).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: "Select @phonepe" }));
    expect(screen.getByText("PhonePe Partners")).toBeInTheDocument();

    const axeRes = await axe.run(container, {
      rules: { "color-contrast": { enabled: false } },
    });
    const severe = axeRes.violations.filter(
      (v) => v.impact === "critical" || v.impact === "serious",
    );
    expect(severe).toEqual([]);
  });

  it("passes structural axe checks on RoutingPlaygroundPage", async () => {
    const { container } = render(
      <Providers>
        <RoutingPlaygroundPage />
      </Providers>,
    );
    const axeRes = await axe.run(container, {
      rules: { "color-contrast": { enabled: false } },
    });
    const severe = axeRes.violations.filter(
      (v) => v.impact === "critical" || v.impact === "serious",
    );
    expect(severe).toEqual([]);
  });
});
