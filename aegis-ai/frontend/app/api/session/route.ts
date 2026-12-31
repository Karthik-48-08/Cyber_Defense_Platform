import { NextRequest, NextResponse } from 'next/server';

const cookie = 'aegis_soc_session';
const gateway = () => (process.env.GATEWAY_URL || 'http://127.0.0.1:18000') + '/api/v1/auth';
const sanitize = (user: Record<string, unknown>) => ({
  id: user.id, username: user.username, role: user.role, must_change_password: user.must_change_password,
});

function validOrigin(request: NextRequest) {
  const origins = (process.env.SOC_SESSION_ORIGINS || 'http://127.0.0.1:13000,http://localhost:13000').split(',');
  return origins.some(origin => origin.trim() === request.headers.get('origin'));
}

async function call(path: string, request: NextRequest, body?: unknown) {
  const token = request.cookies.get(cookie)?.value;
  return fetch(gateway() + path, {
    method: body === undefined ? 'GET' : 'POST',
    headers: { ...(token ? { Authorization: `Bearer ${token}` } : {}), 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: 'no-store',
    signal: AbortSignal.timeout(5000),
  });
}

const failure = (status: number, message: string) => NextResponse.json({ message }, { status });
const unavailable = () => failure(503, 'SOC authentication is unavailable.');

export async function GET(request: NextRequest) {
  if (!request.cookies.has(cookie)) return failure(401, 'Sign in to the SOC.');
  try {
    const response = await call('/me', request);
    return response.ok ? NextResponse.json(sanitize(await response.json()), { headers: { 'Cache-Control': 'no-store' } }) :
      response.status < 500 ? failure(401, 'Session expired.') : unavailable();
  } catch { return unavailable(); }
}

export async function POST(request: NextRequest) {
  if (!validOrigin(request)) return failure(403, 'SOC session origin rejected.');
  let values;
  try { values = await request.json(); } catch { return failure(422, 'Invalid sign-in request.'); }
  if (!values || typeof values.email !== 'string' || typeof values.password !== 'string' ||
    values.email.length > 254 || values.password.length > 256) return failure(422, 'Invalid sign-in request.');
  try {
    const response = await call('/login', request, { email: values.email, password: values.password });
    if (!response.ok) return response.status < 500 ? failure(401, 'Sign-in failed.') : unavailable();
    const data = await response.json();
    const result = NextResponse.json(sanitize(data.user), { headers: { 'Cache-Control': 'no-store' } });
    result.cookies.set(cookie, data.access_token, { httpOnly: true, sameSite: 'strict', path: '/',
      secure: process.env.SOC_SECURE_COOKIE === 'true', maxAge: data.expires_in });
    return result;
  } catch { return unavailable(); }
}

export async function PATCH(request: NextRequest) {
  if (!validOrigin(request)) return failure(403, 'SOC session origin rejected.');
  try {
    const values = await request.json();
    const response = await call('/change-password', request, {
      current_password: values.current_password, new_password: values.new_password,
    });
    if (!response.ok) return response.status < 500 ? failure(422, 'Password change failed. Check both values and password requirements.') : unavailable();
    const result = NextResponse.json({ message: 'Password changed. Sign in again.' });
    result.cookies.delete(cookie);
    return result;
  } catch { return unavailable(); }
}

export async function DELETE(request: NextRequest) {
  if (!validOrigin(request)) return failure(403, 'SOC session origin rejected.');
  if (request.cookies.has(cookie)) {
    try {
      const response = await call('/logout', request, {});
      if (!response.ok && ![401, 403].includes(response.status)) return unavailable();
    } catch { return unavailable(); }
  }
  const result = NextResponse.json({ message: 'Signed out.' });
  result.cookies.delete(cookie);
  return result;
}
