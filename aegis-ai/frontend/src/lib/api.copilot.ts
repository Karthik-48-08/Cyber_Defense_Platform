// ─────────────────────────────────────────────────────────────────────────────
// Copilot API client — shared by the dedicated page and the floating widget.
// Save as src/lib/api.copilot.ts
// ─────────────────────────────────────────────────────────────────────────────

const COPILOT_URL = 'http://localhost:8008';

export interface ActionProposal {
  id: string;
  session_id: string;
  action_type: string;
  target: string;
  reasoning: string;
  risk_level: 'low' | 'medium' | 'high' | 'critical';
  status: string;
  orchestrator_task_id: string | null;
  created_at: string;
}

export interface ChatMessage {
  id: string;
  session_id: string;
  role: 'user' | 'assistant' | 'system';
  content: string;
  action_proposal: Record<string, unknown> | null;
  referenced_entities: Record<string, unknown> | null;
  created_at: string;
}

export interface ChatResponse {
  session_id: string;
  message: ChatMessage;
  action_proposal: ActionProposal | null;
  llm_used: boolean;
}

export interface CopilotSession {
  id: string;
  title: string;
  context_type: string | null;
  context_id: string | null;
  created_at: string;
  updated_at: string;
  message_count: number;
}

export interface SessionDetail extends CopilotSession {
  messages: ChatMessage[];
}

export async function sendChatMessage(params: {
  message: string;
  session_id?: string;
  context_type?: 'incident' | 'alert' | 'asset';
  context_id?: string;
}): Promise<ChatResponse> {
  const res = await fetch(`${COPILOT_URL}/api/v1/copilot/chat`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(params),
  });
  if (!res.ok) throw new Error(`Copilot chat API ${res.status}`);
  return res.json();
}

export async function createSession(params?: {
  context_type?: 'incident' | 'alert' | 'asset';
  context_id?: string;
  title?: string;
}): Promise<CopilotSession> {
  const res = await fetch(`${COPILOT_URL}/api/v1/copilot/sessions`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(params ?? {}),
  });
  if (!res.ok) throw new Error(`Create session API ${res.status}`);
  return res.json();
}

export async function listSessions(limit = 50): Promise<CopilotSession[]> {
  const res = await fetch(`${COPILOT_URL}/api/v1/copilot/sessions?limit=${limit}`);
  if (!res.ok) throw new Error(`List sessions API ${res.status}`);
  return res.json();
}

export async function getSession(sessionId: string): Promise<SessionDetail> {
  const res = await fetch(`${COPILOT_URL}/api/v1/copilot/sessions/${sessionId}`);
  if (!res.ok) throw new Error(`Get session API ${res.status}`);
  return res.json();
}
