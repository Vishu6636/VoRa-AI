import { expect, test, type Page } from "@playwright/test";

const DEMO_POST_ID = "11111111-1111-1111-1111-111111111111";

async function mockApiRoutes(page: Page) {
  if (process.env.PLAYWRIGHT_LIVE === "1") return;

  await page.route("**/healthz", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ status: "ok", service: "VoRa AI", env: "test" }),
    });
  });

  await page.route("**/api/v1/metrics/overview", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        routed_posts: 3,
        blocked_posts: 1,
        active_agents: 8,
        total_notifications: 6,
        notify_rate: 0.75,
        engagement_rate: 0.67,
        avg_relevance_engaged: 0.89,
        avg_relevance_ignored: 0.34,
        delivery_success_rate: 1.0,
        p95_routing_ms: 320,
        recent_daily: [{ date: "2026-12-13", routed_posts: 3, notified: 6, engaged: 4 }],
      }),
    });
  });

  await page.route("**/api/v1/posts?**", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        items: [
          {
            id: DEMO_POST_ID,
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
            moderation: { verdict: "allow", rules_hit: [] },
            routing_summary: {
              mode: "llm_judge",
              config_version: "vora-v0.1",
              stage1: { registered: 8, eligible: 6, drops: { G3_blocked: 1 } },
              stage2: { shortlisted: 3 },
              stage3: { notified: 2 },
            },
            comment_count: 1,
            notified_count: 2,
            created_at: new Date().toISOString(),
            routed_at: new Date().toISOString(),
          },
        ],
        next_cursor: null,
      }),
    });
  });

  await page.route("**/api/v1/demo/swiggy-phonepe", async (route) => {
    await route.fulfill({
      status: 202,
      contentType: "application/json",
      body: JSON.stringify({
        post_id: DEMO_POST_ID,
        post: { id: DEMO_POST_ID },
        routing: { status: "queued" },
      }),
    });
  });

  await page.route(`**/api/v1/posts/${DEMO_POST_ID}`, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        id: DEMO_POST_ID,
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
        moderation: { verdict: "allow", guard_score: 0.0 },
        routing_summary: { mode: "llm_judge" },
        comment_count: 1,
        notified_count: 2,
        created_at: new Date().toISOString(),
        routed_at: new Date().toISOString(),
      }),
    });
  });

  await page.route(`**/api/v1/posts/${DEMO_POST_ID}/routing`, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        post_id: DEMO_POST_ID,
        status: "routed",
        config_version: "vora-v0.1",
        mode: "llm_judge",
        moderation: { verdict: "allow", guard_score: 0 },
        funnel: { registered: 8, stage1_eligible: 6, stage2_shortlist: 3, stage3_notified: 2 },
        stage1_drops: { G3_blocked: 1 },
        timings_ms: { total_ms: 410 },
        candidates: [
          {
            agent: {
              id: "a1",
              handle: "phonepe",
              display_name: "PhonePe Partnerships",
              company: "PhonePe",
              industry: "Payments",
              is_simulated: true,
            },
            interest: "UPI Cashback",
            ann_score: 0.84,
            lexical_bonus: 0.08,
            llm_score: 0.94,
            weight_applied: 1.0,
            final_score: 0.91,
            outcome: "notified",
            stage_reached: 3,
            reason_code: "matched",
            rationale: "Strong co-branded UPI cashback partnership fit.",
            rerank_method: "llm_judge",
            rank: 1,
            delivery_status: "delivered",
          },
        ],
      }),
    });
  });

  await page.route(`**/api/v1/posts/${DEMO_POST_ID}/comments**`, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        items: [
          {
            id: "c1",
            post_id: DEMO_POST_ID,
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
            body: "PhonePe confirms 5% instant UPI cashback partner funding.",
            origin: "sim_agent",
            status: "visible",
            created_at: new Date().toISOString(),
          },
        ],
        next_cursor: null,
      }),
    });
  });

  await page.route("**/api/v1/hardware/capabilities**", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        mode: "fixture",
        profile: "thinkpad-nvme",
        simulated: true,
        provider: "groq",
        tools_available: ["cpu_summary", "memory_usage", "memory_slots", "gpu_devices"],
        tools_missing: { gpu_nvidia: "Not present" },
        sudo_enabled: false,
        available_profiles: ["thinkpad-nvme", "gaming-nvidia", "minimal-vm"],
      }),
    });
  });

  await page.route("**/api/v1/hardware/tools**", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify([
        {
          name: "memory_slots",
          description: "Inspect physical RAM DIMM slots",
          source: "dmidecode -t 16 -t 17",
          requires_root: true,
          available: true,
          unavailable_reason: null,
        },
      ]),
    });
  });

  await page.route("**/api/v1/hardware/sessions", async (route) => {
    await route.fulfill({
      status: 201,
      contentType: "application/json",
      body: JSON.stringify({
        id: "33333333-3333-3333-3333-333333333333",
        profile: "thinkpad-nvme",
        mode: "fixture",
        simulated: true,
        provider: "groq",
        created_at: new Date().toISOString(),
        last_active_at: new Date().toISOString(),
        messages: [],
      }),
    });
  });

  await page.route("**/api/v1/hardware/sessions/*/messages", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        session_id: "33333333-3333-3333-3333-333333333333",
        answer: "You have 16 GB installed in 1 of 2 slots (board max 64 GB); you can add up to 32 GB.",
        grounded: true,
        ungrounded_claims: [],
        tool_trace: [
          {
            tool: "memory_slots",
            status: "ok",
            source: "fixture:thinkpad-nvme:dmidecode -t 16 -t 17",
            took_ms: 2,
            cached: false,
            data: { total_slots: 2, used_slots: 1, free_slots: 1, max_capacity_human: "64 GB" },
            hint: null,
          },
        ],
        mode: "fixture",
        profile: "thinkpad-nvme",
        simulated: true,
        provider: "groq",
      }),
    });
  });

  await page.route("**/api/v1/graph", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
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
            display_name: "PhonePe Partnerships",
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
            post_id: DEMO_POST_ID,
          },
        ],
      }),
    });
  });
}

test.describe("VoRa AI E2E Smoke Suite", () => {
  test("feed loads, theme toggles, and 360px mobile layout has zero horizontal overflow", async ({
    page,
  }) => {
    await mockApiRoutes(page);
    await page.goto("/");

    await expect(page.getByText("Semantic Relevance & Hardware Intelligence Hub")).toBeVisible();
    await expect(page.getByText("Diwali: 5% off all food deliveries + UPI cashback")).toBeVisible();

    const html = page.locator("html");
    const themeBefore = await html.getAttribute("data-theme");
    await page.getByRole("button", { name: "Toggle color theme" }).click();
    const themeAfter = await html.getAttribute("data-theme");
    expect(themeAfter).not.toBe(themeBefore);

    await page.setViewportSize({ width: 360, height: 780 });
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth > document.documentElement.clientWidth,
    );
    expect(overflow).toBe(false);
  });

  test("demo CTA launches /posts/[id] pipeline walkthrough and renders PhonePe reply", async ({
    page,
  }) => {
    await mockApiRoutes(page);
    await page.goto("/");

    await page.getByRole("button", { name: /Run Swiggy .* PhonePe Demo/i }).click();
    await page.waitForURL(`**/posts/${DEMO_POST_ID}`);

    await expect(page.getByText(/Live Pipeline Walkthrough/i)).toBeVisible();
    await expect(
      page.getByText("PhonePe confirms 5% instant UPI cashback partner funding."),
    ).toBeVisible();
  });

  test("hardware chat displays SIMULATED badge, grounded answer, and expandable tool trace", async ({
    page,
  }) => {
    await mockApiRoutes(page);
    await page.goto("/hardware");

    await expect(page.getByText("SIMULATED", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: "Can I add more RAM, and how much?" }).click();

    await expect(page.getByText(/16 GB installed in 1 of 2 slots/i)).toBeVisible();
    await expect(page.getByText("grounded", { exact: true })).toBeVisible();

    // Expand tool trace row inside response
    await page.getByRole("button", { name: /memory_slots.*ok/i }).first().click();
    await expect(page.getByText(/fixture:thinkpad-nvme:dmidecode/i)).toBeVisible();
  });

  test("network page degrades gracefully to interactive 2D SVG graph under reduced motion", async ({
    page,
  }) => {
    await page.emulateMedia({ reducedMotion: "reduce" });
    await mockApiRoutes(page);
    await page.goto("/network");

    await expect(page.getByRole("group", { name: /2D Agent Network Graph/i })).toBeVisible();
  });
});
