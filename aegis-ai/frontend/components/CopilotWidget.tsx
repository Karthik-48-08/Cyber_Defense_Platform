'use client';

import { useEffect, useRef, useState } from 'react';
import {
  sendChatMessage,
  ChatMessage,
  ActionProposal,
} from '@/lib/api.copilot';

// ─── Risk color helper ────────────────────────────────────────────────────────

const RISK_COLORS: Record<string, string> = {
  low: '#3b82f6',
  medium: '#f59e0b',
  high: '#ff8800',
  critical: '#ff4444',
};

interface CopilotWidgetProps {
  contextType?: 'incident' | 'alert' | 'asset';
  contextId?: string;
}

export default function CopilotWidget({ contextType, contextId }: CopilotWidgetProps) {
  const [open, setOpen] = useState(false);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [sessionId, setSessionId] = useState<string | undefined>(undefined);
  const [input, setInput] = useState('');
  const [sending, setSending] = useState(false);
  const [proposals, setProposals] = useState<Record<string, ActionProposal>>({});
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'smooth' });
  }, [messages]);

  // Reset session when context changes (e.g. navigating to a different incident)
  useEffect(() => {
    if (contextId) {
      setSessionId(undefined);
      setMessages([]);
    }
  }, [contextType, contextId]);

  const send = async () => {
    const text = input.trim();
    if (!text || sending) return;
    setInput('');
    setSending(true);

    const userMsg: ChatMessage = {
      id: `temp-${Date.now()}`,
      session_id: sessionId ?? '',
      role: 'user',
      content: text,
      action_proposal: null,
      referenced_entities: null,
      created_at: new Date().toISOString(),
    };
    setMessages((m) => [...m, userMsg]);

    try {
      const resp = await sendChatMessage({
        message: text,
        session_id: sessionId,
        context_type: contextType,
        context_id: contextId,
      });
      setSessionId(resp.session_id);
      setMessages((m) => [...m, resp.message]);
      if (resp.action_proposal) {
        setProposals((p) => ({ ...p, [resp.message.id]: resp.action_proposal! }));
      }
    } catch (e) {
      setMessages((m) => [
        ...m,
        {
          id: `err-${Date.now()}`,
          session_id: sessionId ?? '',
          role: 'assistant',
          content: `Couldn't reach the copilot service. Is it running on port 8008? (${e instanceof Error ? e.message : 'unknown error'})`,
          action_proposal: null,
          referenced_entities: null,
          created_at: new Date().toISOString(),
        },
      ]);
    } finally {
      setSending(false);
    }
  };

  return (
    <>
      {/* Floating launcher button */}
      {!open && (
        <button
          onClick={() => setOpen(true)}
          style={{
            position: 'fixed',
            bottom: 24,
            left: 24,
            width: 56,
            height: 56,
            borderRadius: '50%',
            background: 'linear-gradient(135deg, #00d4ff, #a855f7)',
            border: 'none',
            cursor: 'pointer',
            boxShadow: '0 4px 20px rgba(0,212,255,0.4)',
            fontSize: 24,
            zIndex: 1000,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
          }}
          title="Ask Aegis Copilot"
        >
          🤖
        </button>
      )}

      {/* Chat panel */}
      {open && (
        <div
          style={{
            position: 'fixed',
            bottom: 24,
            left: 24,
            width: 380,
            height: 540,
            background: '#0d1526',
            backdropFilter: 'blur(8px)',
            border: '1px solid #1f2937',
            borderRadius: 12,
            boxShadow: '0 8px 40px rgba(0,0,0,0.5)',
            display: 'flex',
            flexDirection: 'column',
            zIndex: 1000,
            overflow: 'hidden',
          }}
        >
          {/* Header */}
          <div
            style={{
              padding: '12px 16px',
              borderBottom: '1px solid #1f2937',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              background: 'rgba(0,212,255,0.04)',
            }}
          >
            <div>
              <div style={{ fontSize: 13, fontWeight: 700, color: '#e5e7eb', display: 'flex', alignItems: 'center', gap: 6 }}>
                🤖 Aegis Copilot
              </div>
              {contextType && contextId && (
                <div style={{ fontSize: 10, color: '#6b7280' }}>
                  Context: {contextType} {contextId}
                </div>
              )}
            </div>
            <button
              onClick={() => setOpen(false)}
              style={{ background: 'none', border: 'none', color: '#6b7280', cursor: 'pointer', fontSize: 16 }}
            >
              ✕
            </button>
          </div>

          {/* Messages */}
          <div ref={scrollRef} style={{ flex: 1, overflowY: 'auto', padding: 12 }}>
            {messages.length === 0 && (
              <div style={{ textAlign: 'center', color: '#4b5563', fontSize: 12, marginTop: 40, padding: '0 16px' }}>
                Ask me about alerts, incidents, or what to do next.
                {contextType && contextId && (
                  <div style={{ marginTop: 8 }}>
                    I have context loaded for this {contextType}.
                  </div>
                )}
              </div>
            )}

            {messages.map((m) => (
              <div key={m.id} style={{ marginBottom: 12 }}>
                <div
                  style={{
                    display: 'flex',
                    justifyContent: m.role === 'user' ? 'flex-end' : 'flex-start',
                  }}
                >
                  <div
                    style={{
                      maxWidth: '85%',
                      padding: '8px 12px',
                      borderRadius: 10,
                      fontSize: 13,
                      lineHeight: 1.5,
                      background: m.role === 'user' ? 'rgba(0,212,255,0.12)' : 'rgba(255,255,255,0.04)',
                      color: m.role === 'user' ? '#00d4ff' : '#e5e7eb',
                      border: m.role === 'user' ? '1px solid rgba(0,212,255,0.2)' : '1px solid #1f2937',
                    }}
                  >
                    {m.content}
                  </div>
                </div>

                {proposals[m.id] && (
                  <ProposalCard proposal={proposals[m.id]} />
                )}
              </div>
            ))}

            {sending && (
              <div style={{ fontSize: 12, color: '#6b7280', padding: '4px 12px' }}>
                Aegis Copilot is thinking…
              </div>
            )}
          </div>

          {/* Input */}
          <div style={{ padding: 10, borderTop: '1px solid #1f2937', display: 'flex', gap: 8 }}>
            <input
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && send()}
              placeholder="Ask the copilot…"
              style={{
                flex: 1,
                background: '#111827',
                border: '1px solid #374151',
                borderRadius: 8,
                padding: '8px 12px',
                color: '#e5e7eb',
                fontSize: 13,
                outline: 'none',
              }}
            />
            <button
              onClick={send}
              disabled={sending || !input.trim()}
              style={{
                padding: '8px 14px',
                borderRadius: 8,
                border: 'none',
                background: input.trim() ? '#00d4ff' : '#374151',
                color: input.trim() ? '#0a0f1e' : '#6b7280',
                cursor: input.trim() ? 'pointer' : 'not-allowed',
                fontSize: 13,
                fontWeight: 600,
              }}
            >
              Send
            </button>
          </div>
        </div>
      )}
    </>
  );
}

// ─── Action proposal card ──────────────────────────────────────────────────────

function ProposalCard({ proposal }: { proposal: ActionProposal }) {
  const color = RISK_COLORS[proposal.risk_level] ?? '#6b7280';
  return (
    <div
      style={{
        marginTop: 6,
        padding: '10px 12px',
        background: `${color}0d`,
        border: `1px solid ${color}44`,
        borderRadius: 8,
        fontSize: 12,
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 6 }}>
        <span style={{ fontSize: 14 }}>⚠️</span>
        <span style={{ fontWeight: 700, color }}>Proposed Action</span>
        <span
          style={{
            marginLeft: 'auto',
            fontSize: 10,
            padding: '1px 6px',
            borderRadius: 3,
            background: `${color}22`,
            color,
            textTransform: 'uppercase',
          }}
        >
          {proposal.risk_level}
        </span>
      </div>
      <div style={{ color: '#e5e7eb', marginBottom: 4 }}>
        <strong>{proposal.action_type.replace(/_/g, ' ')}</strong> on{' '}
        <code style={{ color: '#00d4ff' }}>{proposal.target}</code>
      </div>
      <div style={{ color: '#9ca3af', marginBottom: 8 }}>{proposal.reasoning}</div>
      <div style={{ fontSize: 11, color: '#6b7280' }}>
        {proposal.orchestrator_task_id
          ? `Pending approval as task ${proposal.orchestrator_task_id}`
          : 'This requires manual approval in Agent Tasks before it runs.'}
      </div>
    </div>
  );
}
