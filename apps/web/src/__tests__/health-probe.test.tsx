import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { HealthProbe } from "@/components/health-probe";

describe("HealthProbe", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("displays connected backend status when /healthz returns 200", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify({ status: "ok", service: "VoRa AI", env: "test" }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );

    render(<HealthProbe />);

    await waitFor(() => {
      expect(screen.getByText(/Connected to VoRa AI/i)).toBeInTheDocument();
    });
  });
});
