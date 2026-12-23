import { demoAuthorized, challenge } from "../../../../lib/demo-auth";

export const maxDuration = 60;

export async function POST(request: Request) {
  if (!demoAuthorized(request)) return challenge();
  const origin = process.env.DEMO_FRONTEND_ORIGIN;
  if (!origin?.startsWith("https://") || request.headers.get("origin") !== origin)
    return new Response(null, { status: 403 });
  if (request.headers.get("content-type")?.split(";")[0] !== "application/json")
    return new Response(null, { status: 415 });
  const token = process.env.DEMO_BACKEND_TOKEN;
  if (!token || token.length < 32)
    return new Response(null, { status: 503 });
  const reader = request.body?.getReader();
  if (!reader) return new Response(null, { status: 400 });
  const bytes = new Uint8Array(4096);
  let count = 0;
  const timer = setTimeout(() => { void reader.cancel().catch(() => {}); }, 5000);
  const deadline = Date.now() + 5000;
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (Date.now() >= deadline) return new Response(null, { status: 408 });
      if (done) break;
      if (count + value.length > bytes.length) {
        await reader.cancel();
        return new Response(null, { status: 413 });
      }
      bytes.set(value, count);
      count += value.length;
    }
  } finally {
    clearTimeout(timer);
    reader.releaseLock();
  }
  try {
    const upstream = await fetch("http://127.0.0.1:8000/chat/stream", {
      method: "POST", redirect: "error", cache: "no-store", body: bytes.subarray(0, count),
      headers: { "Authorization": "Bearer " + token, "Content-Type": "application/json" },
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(50_000)]),
    });
    if (!upstream.ok || !upstream.headers.get("content-type")?.startsWith("text/event-stream")) {
      await upstream.body?.cancel();
      const limit = upstream.headers.get("X-EIH-Demo-Limit");
      const headers = new Headers({ "Cache-Control": "private, no-store" });
      if (upstream.status === 429 && (limit === "busy" || limit === "quota")) {
        headers.set("X-EIH-Demo-Limit", limit);
      }
      return new Response(null, {
        status: [408, 413, 422, 429, 503].includes(upstream.status) ? upstream.status : 502,
        headers,
      });
    }
    return new Response(upstream.body, { headers: {
      "Content-Type": "text/event-stream", "Cache-Control": "private, no-store, no-transform",
      "X-Content-Type-Options": "nosniff",
    } });
  } catch {
    return new Response(null, { status: 502 });
  }
}
