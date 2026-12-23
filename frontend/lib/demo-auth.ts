import { createHash, timingSafeEqual } from "node:crypto";

export function demoAuthorized(request: Request) {
  const password = process.env.DEMO_VISITOR_PASSWORD;
  if (process.env.EIH_DEMO_MODE !== "1" || !password || password.length < 32) return false;
  const expected = "Basic " + Buffer.from("visitor:" + password).toString("base64");
  const digest = (s: string) => createHash("sha256").update(s).digest();
  return timingSafeEqual(digest(request.headers.get("authorization") ?? ""), digest(expected));
}

export function challenge() {
  return new Response("Invitation required", { status: 401, headers: {
    "WWW-Authenticate": 'Basic realm="EIH portfolio", charset="UTF-8"', "Cache-Control": "private, no-store",
  } });
}
