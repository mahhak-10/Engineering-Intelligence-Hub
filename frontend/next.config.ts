import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  ...(process.env.EIH_DEMO_MODE === "1" ? { output: "standalone", compress: false } : {}),
};

export default nextConfig;
