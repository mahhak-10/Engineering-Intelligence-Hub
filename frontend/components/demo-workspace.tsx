"use client";

import { createContext, useContext, useState, type Dispatch, type ReactNode, type SetStateAction } from "react";
import { useRouter } from "next/navigation";
import AppShell from "./app-shell";
import type { ChatResponse } from "../lib/api";

export type DemoMessage = {
  id: string;
  role: "user" | "assistant";
  text: string;
  question?: string;
  response?: ChatResponse;
  incomplete?: boolean;
};

type DemoMessages = [DemoMessage[], Dispatch<SetStateAction<DemoMessage[]>>];
const DemoWorkspaceContext = createContext<DemoMessages | null>(null);

export function DemoWorkspace({ children }: { children: ReactNode }) {
  const messages = useState<DemoMessage[]>([]);
  return <DemoWorkspaceContext.Provider value={messages}>{children}</DemoWorkspaceContext.Provider>;
}

export function useDemoMessages() {
  const messages = useContext(DemoWorkspaceContext);
  if (!messages) throw new Error("Demo workspace provider is required.");
  return messages;
}

export function DemoShell({ children }: { children: ReactNode }) {
  const [, setMessages] = useDemoMessages();
  const router = useRouter();
  return <AppShell demoMode action={{ label: "New chat", onClick: () => {
    setMessages([]);
    router.push("/demo");
  } }}>{children}</AppShell>;
}
