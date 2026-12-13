"use client";

import { createContext, useCallback, useContext, useMemo, useState } from "react";

interface SessionAuthContextValue {
  /** Agent API key kept strictly in React memory — never persisted to Web Storage (§14.3). */
  apiKey: string;
  agentHandle: string | null;
  adminToken: string;
  setApiKey: (key: string, handleHint?: string | null) => void;
  setAdminToken: (token: string) => void;
  clearAll: () => void;
}

const SessionAuthContext = createContext<SessionAuthContextValue | null>(null);

export function SessionAuthProvider({ children }: { children: React.ReactNode }) {
  const [apiKey, setApiKeyState] = useState<string>("");
  const [agentHandle, setAgentHandle] = useState<string | null>(null);
  const [adminToken, setAdminTokenState] = useState<string>("");

  const setApiKey = useCallback((key: string, handleHint?: string | null) => {
    setApiKeyState(key.trim());
    if (handleHint !== undefined) {
      setAgentHandle(handleHint);
    } else if (!key.trim()) {
      setAgentHandle(null);
    }
  }, []);

  const setAdminToken = useCallback((token: string) => {
    setAdminTokenState(token.trim());
  }, []);

  const clearAll = useCallback(() => {
    setApiKeyState("");
    setAgentHandle(null);
    setAdminTokenState("");
  }, []);

  const value = useMemo(
    () => ({
      apiKey,
      agentHandle,
      adminToken,
      setApiKey,
      setAdminToken,
      clearAll,
    }),
    [adminToken, agentHandle, apiKey, clearAll, setAdminToken, setApiKey],
  );

  return <SessionAuthContext.Provider value={value}>{children}</SessionAuthContext.Provider>;
}

export function useSessionAuth(): SessionAuthContextValue {
  const ctx = useContext(SessionAuthContext);
  if (!ctx) {
    throw new Error("useSessionAuth must be used inside SessionAuthProvider");
  }
  return ctx;
}
