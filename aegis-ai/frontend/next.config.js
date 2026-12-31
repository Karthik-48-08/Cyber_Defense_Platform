/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  async rewrites() {
    return [
      {
        source: "/api/monitored-events",
        destination: `${process.env.TELEMETRY_COLLECTOR_URL || "http://127.0.0.1:8002"}/api/v1/telemetry/search`,
      },
      {
        source: "/api/detection/:path*",
        destination: `${process.env.DETECTION_ENGINE_URL || "http://127.0.0.1:8004"}/:path*`,
      },
      {
        source: "/api/orchestrator/:path*",
        destination: `${process.env.AGENT_ORCHESTRATOR_URL || "http://127.0.0.1:8005"}/:path*`,
      },
      {
        source: "/api/gateway/:path*",
        destination: `${process.env.GATEWAY_URL || "http://127.0.0.1:18000"}/api/v1/:path*`,
      },
      {
        source: "/api/assets/:path*",
        destination: "http://localhost:8001/api/v1/:path*",
      },
      {
        source: "/api/telemetry/:path*",
        destination: "http://localhost:8002/api/v1/:path*",
      },
    ];
  },
};

module.exports = nextConfig;
