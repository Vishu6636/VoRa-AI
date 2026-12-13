import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppShell } from "@/components/app-shell";
import { Providers } from "@/components/providers";

vi.mock("next/navigation", () => ({
  usePathname: () => "/",
  useRouter: () => ({
    push: vi.fn(),
    prefetch: vi.fn(),
  }),
}));

describe("AppShell health status and navigation", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("probes /healthz on mount, displays live API status, and marks active route", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ status: "ok", service: "VoRa AI", env: "test" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    render(
      <Providers>
        <AppShell>
          <div>Shell Content</div>
        </AppShell>
      </Providers>,
    );

    expect(screen.getByText("Shell Content")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Feed" })).toHaveAttribute("aria-current", "page");

    await waitFor(() => {
      expect(screen.getByText(/^API \d+ms$/i)).toBeInTheDocument();
    });
  });
});
