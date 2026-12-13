import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MotionConfig } from "framer-motion";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Providers } from "@/components/providers";
import { ExpandableDrawer, SimulatedBadge } from "@/components/ui/primitives";
import { apiRequest, getServerStatus } from "@/lib/api/client";
import { SessionAuthProvider, useSessionAuth } from "@/lib/auth-context";

function AuthMemoryHarness() {
  const { apiKey, agentHandle, adminToken, setApiKey, setAdminToken } = useSessionAuth();
  return (
    <div>
      <span data-testid="auth-state">
        {agentHandle ? `${agentHandle}:${apiKey}:${adminToken}` : "anon"}
      </span>
      <button
        type="button"
        onClick={() => {
          setApiKey("vora_test1234_secret", "swiggy");
          setAdminToken("admin_mem_only");
        }}
      >
        Set Key
      </button>
    </div>
  );
}

describe("VoRa AI M5 Integration & Security", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("retries cold-start 503 responses and parses ApiError cleanly", async () => {
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(new Response("waking", { status: 503 }))
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ status: "ok", service: "VoRa AI", env: "test" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );

    const res = await apiRequest<{ status: string }>("/healthz", { retryColdStart: true });
    expect(res.status).toBe("ok");
    expect(fetchSpy).toHaveBeenCalledTimes(2);
    expect(getServerStatus().state).toBe("online");
  });

  it("keeps API keys & admin tokens strictly in component memory with zero Web Storage writes", async () => {
    const lsSpy = vi.spyOn(Storage.prototype, "setItem");

    render(
      <SessionAuthProvider>
        <AuthMemoryHarness />
      </SessionAuthProvider>,
    );

    expect(screen.getByTestId("auth-state")).toHaveTextContent("anon");
    fireEvent.click(screen.getByRole("button", { name: "Set Key" }));

    await waitFor(() => {
      expect(screen.getByTestId("auth-state")).toHaveTextContent(
        "swiggy:vora_test1234_secret:admin_mem_only",
      );
    });
    expect(lsSpy).not.toHaveBeenCalled();

    // Even under full Providers, only UI theme can touch storage — never secret tokens
    render(
      <Providers>
        <AuthMemoryHarness />
      </Providers>,
    );
    fireEvent.click(screen.getAllByRole("button", { name: "Set Key" })[1]);
    for (const call of lsSpy.mock.calls) {
      expect(String(call[1])).not.toContain("vora_");
      expect(String(call[1])).not.toContain("admin_mem_only");
    }
  });

  it("renders Valmora ExpandableDrawer & SimulatedBadge with plain-text safety", () => {
    const maliciousText = "<script>window.__xss=true</script>";
    render(
      <MotionConfig reducedMotion="always">
        <SimulatedBadge />
        <ExpandableDrawer summary={<span>Inspect Candidate</span>}>
          <p>{maliciousText}</p>
        </ExpandableDrawer>
      </MotionConfig>,
    );

    expect(screen.getByText("SIMULATED")).toBeInTheDocument();
    expect(screen.queryByText(maliciousText)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Inspect Candidate/i }));
    expect(screen.getByText(maliciousText)).toBeInTheDocument();
    expect(document.querySelector("script")).toBeNull();
  });
});
