import { NextResponse } from 'next/server';

export async function GET() {
  const services = [
    { name: 'Gateway', origin: process.env.GATEWAY_URL || 'http://127.0.0.1:18000' },
    { name: 'Telemetry collector', origin: process.env.TELEMETRY_COLLECTOR_URL || 'http://127.0.0.1:18002' },
    { name: 'Detection engine', origin: process.env.DETECTION_ENGINE_URL || 'http://127.0.0.1:18004', path: '/api/v1/health' },
    { name: 'Response orchestrator', origin: process.env.AGENT_ORCHESTRATOR_URL || 'http://127.0.0.1:18005' },
  ];
  const results = await Promise.all(services.map(async ({ name, origin, path }) => {
    try {
      const response = await fetch(origin + (path || '/health'), { cache: 'no-store', signal: AbortSignal.timeout(5000) });
      if (!response.ok) return { name, status: 'unavailable' };
      const health = await response.json();
      return { name, status: health.status === 'degraded' ? 'degraded' : 'online' };
    } catch { return { name, status: 'unavailable' }; }
  }));
  return NextResponse.json(results, { headers: { 'Cache-Control': 'no-store' } });
}
