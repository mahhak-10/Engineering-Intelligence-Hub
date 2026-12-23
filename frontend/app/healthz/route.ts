export const dynamic = "force-dynamic";

export async function GET() {
  if (process.env.EIH_DEMO_MODE !== "1") return new Response(null, { status: 404 });
  try {
    const result = await fetch("http://127.0.0.1:8000/health", {
      cache: "no-store", redirect: "error", signal: AbortSignal.timeout(1500),
    });
    await result.body?.cancel();
    return new Response(null, { status: result.ok ? 204 : 503 });
  } catch {
    return new Response(null, { status: 503 });
  }
}
