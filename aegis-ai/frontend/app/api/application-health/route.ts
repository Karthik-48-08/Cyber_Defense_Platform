import { readFile } from 'node:fs/promises';
import { resolve } from 'node:path';

export const dynamic = 'force-dynamic';

interface RegisteredApplication {
  application_id: string;
  asset_id: string;
  port: number;
}

const portOverrides: Record<string, string | undefined> = {
  'aegis-demo-store': process.env.STORE_PORT,
  'aegis-employee-portal': process.env.EMPLOYEE_PORT,
};

async function check(app: RegisteredApplication) {
  const offline = { asset_id: app.asset_id, status: 'offline' };
  const port = Number(portOverrides[app.application_id] ?? app.port);
  if (!Number.isInteger(port) || port < 1024 || port > 65535) return offline;
  try {
    const response = await fetch(`http://127.0.0.1:${port}/health`, {
      signal: AbortSignal.timeout(3500), redirect: 'error', cache: 'no-store',
    });
    if (!response.ok) return offline;
    const data = await response.json();
    if (data.status !== 'ok' || data.asset_id !== app.asset_id || data.application_id !== app.application_id) return offline;
    return {
      asset_id: app.asset_id,
      status: 'online',
      pending_telemetry: data.pendingTelemetry,
      app_url: `http://127.0.0.1:${port}/`,
    };
  } catch {
    return offline;
  }
}

export async function GET() {
  const file = resolve(process.cwd(), '../services/detection-engine/app/monitored_applications.json');
  const apps: RegisteredApplication[] = JSON.parse(await readFile(file, 'utf8'));
  return Response.json(await Promise.all(apps.map(check)), { headers: { 'Cache-Control': 'no-store' } });
}
