import { NextRequest, NextResponse } from "next/server";
import { challenge, demoAuthorized } from "./lib/demo-auth";

// One Node process per demo instance. Ignore visitor-supplied forwarding headers.
let failures = 0;
let resetAt = 0;
const demoPages = new Set(["/demo", "/demo/dashboard", "/demo/library"]);

export function proxy(request: NextRequest) {
  if (process.env.EIH_DEMO_MODE !== "1") {
    return process.env.VERCEL === "1" ? new Response(null, { status: 503 }) : NextResponse.next();
  }
  const path = request.nextUrl.pathname;
  if (path === "/healthz" && request.method === "GET") return NextResponse.next();
  if (Date.now() >= resetAt) {
    failures = 0;
    resetAt = Date.now() + 60_000;
  }
  if (!demoAuthorized(request)) {
    if (failures >= 20) {
      return new Response(null, { status: 429, headers: {
        "Retry-After": String(Math.max(1, Math.ceil((resetAt - Date.now()) / 1000))),
        "Cache-Control": "no-store",
      } });
    }
    if (request.headers.has("authorization")) failures++;
    return challenge();
  }
  if (path === "/") return NextResponse.redirect(new URL("/demo", request.url));
  const isRead = request.method === "GET" || request.method === "HEAD";
  if (!(isRead && demoPages.has(path)) && !(request.method === "POST" && path === "/api/demo/chat"))
    return new Response(null, { status: 404 });
  const response = NextResponse.next();
  response.headers.set("Cache-Control", "private, no-store");
  return response;
}

export const config = { matcher: ["/((?!_next/static/).*)"] };
