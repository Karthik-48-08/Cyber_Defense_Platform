// Aegis AI — Typed API Client

const DETECTION_URL = process.env.NEXT_PUBLIC_DETECTION_ENGINE_URL || '/api/detection';
const AGENT_URL = process.env.NEXT_PUBLIC_AGENT_URL || '/api/orchestrator';

export interface SocSession { id: string; username: string; role: string; must_change_password: boolean }
export interface ResponseTransition { id: number; stage: string; actor_name: string | null; actor_role: string | null;
  reason: string | null; occurred_at: string }
export const fetchSocSession = () => apiFetch<SocSession>('/api/session');
export const fetchResponseAudit = (id: string) => apiFetch<ResponseTransition[]>(`${AGENT_URL}/api/v1/tasks/${encodeURIComponent(id)}/audit`);
export interface InvestigationSummary {
  incident_id: string;
  status: string;
  generation: number;
  applications: string[];
  response_task_id: string | null;
}
export interface InvestigationStep {
  id: string;
  name: string;
  responsibility: string;
  status: string;
  attempt: number;
  generation: number;
  started_at: string;
  duration_ms: number | null;
  output: Record<string, unknown> | null;
  error: string | null;
}
export interface InvestigationReport {
  incident_id: string;
  simulation_run_id: string | null;
  severity: string | null;
  application_ids: string[];
  investigation: {
    timeline?: Array<{ id: string; occurrence_id: string; asset_id: string; application_id: string; timestamp: string;
      operation: string; outcome: string; alert_ids: string[]; features: Record<string, number> }>;
  };
  alerts: Array<{ id: string; rule_id: string; origin: string; event_id: string | null; severity: string }>;
  shadow_scores: Array<{ event_id: string; model_version: string; prediction: string; anomaly_score: number }>;
  knowledge: Array<{ id: string; title: string; excerpt: string; source: string; similarity: number }>;
  explanation: { mode?: string; model_status?: string; model?: string; summary?: string; focused_guidance_id?: string; uncertainty?: string;
    findings?: Array<{ alert_id: string; event_id: string | null; statement: string }> };
  response: { status: string; playbook?: string; task_id?: string; approved_at?: string;
    steps?: Array<{ action_type: string }>; actions?: Array<{ action_type: string; status: string; simulated: boolean }> };
  limitations: string[];
}
const INVESTIGATIONS = `${AGENT_URL}/api/v1/investigations`;
export const fetchInvestigations = (app = '') =>
  apiFetch<InvestigationSummary[]>(`${INVESTIGATIONS}?${new URLSearchParams(app ? { application_id: app } : {})}`);
export const fetchInvestigation = (id: string) =>
  apiFetch<InvestigationSummary & { history: InvestigationStep[] }>(`${INVESTIGATIONS}/${encodeURIComponent(id)}`);
export const fetchInvestigationReport = async (id: string, signal: AbortSignal) => {
  const response = await fetch(`${INVESTIGATIONS}/${encodeURIComponent(id)}/report`, { cache: 'no-store', signal });
  if (response.status === 404) return null;
  if (!response.ok) throw new Error('Report API unavailable');
  return await response.json() as InvestigationReport;
};
export const retryInvestigation = (id: string) =>
  apiFetch<InvestigationSummary>(`${INVESTIGATIONS}/${encodeURIComponent(id)}/retry`, { method: 'POST' });
export const investigationDownload = (id: string) => `${INVESTIGATIONS}/${encodeURIComponent(id)}/report?download=true`;
export const investigationCitation = (path: string) => `${AGENT_URL}${path}`;
export interface KnowledgeReference { id: string; title: string; excerpt: string; source: string }
export const fetchKnowledgeCatalog = () => apiFetch<KnowledgeReference[]>(`${AGENT_URL}/api/v1/investigation-knowledge`);
export interface MLRefinement {
  source_model_version: string;
  policy: string;
  threshold: number;
  results: Record<'baseline' | 'refined', MLResult>;
  splits: { validation: MLPartition; test: MLPartition };
}
export const fetchMLRefinement = () => apiFetch<MLRefinement>(`${DETECTION_URL}/api/v1/ml/refinement`);

// ── Types ──────────────────────────────────────────────────────────────────────

export interface DetectionStats {
  total_alerts: number;
  open_alerts: number;
  suppressed_alerts: number;
  total_incidents: number;
  open_incidents: number;
  rules_loaded: number;
  ml_model_trained: boolean;
  alerts_last_hour: number;
}

export interface Alert {
  id: string;
  rule_id: string;
  asset_id: string | null;
  severity: 'critical' | 'high' | 'medium' | 'low' | 'info';
  status: 'open' | 'in_progress' | 'suppressed' | 'closed';
  mitre_technique: string | null;
  confidence_score: number;
  anomaly_score: number | null;
  llm_validated: boolean | null;
  suppressed_by_llm: boolean;
  evidence: Record<string, unknown>;
  source_event_id: string | null;
  source_log_type: string | null;
  source_timestamp: string | null;
  incident_id: string | null;
  created_at: string;
  updated_at: string | null;
}

export interface Incident {
  id: string;
  title: string;
  description: string | null;
  severity: 'critical' | 'high' | 'medium' | 'low' | 'info';
  status: 'open' | 'investigating' | 'contained' | 'resolved';
  mitre_techniques: string[];
  affected_assets: string[];
  alert_count: number;
  correlation_key: string | null;
  first_seen: string;
  last_seen: string;
  extra_data: Record<string, unknown> | null;
  created_at: string;
  updated_at: string | null;
}

export interface DetectionRule {
  id: string;
  rule_id: string;
  title: string;
  description: string | null;
  severity: string;
  mitre_technique: string | null;
  mitre_tactic: string | null;
  rule_type: string;
  enabled: boolean;
  false_positive_rate: number;
  hit_count: number;
  extra_data: Record<string, unknown> | null;
  created_at: string;
  updated_at: string | null;
}

export interface AgentTask {
  id: string;
  incident_id: string;
  incident_title: string;
  severity: string;
  status: 'pending_approval' | 'approved' | 'executing' | 'completed' | 'failed' | 'cancelled' | 'rejected';
  triage: {
    urgency_score: number;
    attack_stage: string;
    recommended_response_tier: string;
    summary: string;
    key_indicators: string[];
  } | null;
  selected_playbook: string | null;
  playbook_steps: Array<{ action_type: string; target: string; order: number }> | null;
  actions_results: ActionResult[] | null;
  approval_notes: string | null;
  approved_by: string | null;
  approved_at: string | null;
  created_at: string;
  updated_at: string | null;
}

export interface ActionResult {
  action_id: string;
  action_type: string;
  target: string;
  status: 'success' | 'failed' | 'skipped';
  result_data: Record<string, unknown>;
  duration_ms: number;
  executed_at: string;
}

export interface ActionLog {
  id: string;
  task_id: string;
  action_type: string;
  target: string;
  status: string;
  result_data: Record<string, unknown>;
  duration_ms: number;
  executed_at: string;
}

export interface AgentStats {
  total_tasks: number;
  by_status: Record<string, number>;
  by_playbook: Record<string, number>;
  avg_execution_time_ms: number;
  pending_approval_count: number;
}

export interface AnalyzeResult {
  alerts_created: number;
  alerts: Alert[];
}

// ── Fetch helper ───────────────────────────────────────────────────────────────

async function apiFetch<T>(url: string, options?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    cache: 'no-store',
    ...options,
    headers: { 'Content-Type': 'application/json', ...options?.headers },
  });
  if (!res.ok) {
    const text = await res.text().catch(() => res.statusText);
    throw new Error(`${res.status}: ${text}`);
  }
  return res.json();
}

// ── Detection Engine ───────────────────────────────────────────────────────────

export const fetchStats = () =>
  apiFetch<DetectionStats>(`${DETECTION_URL}/api/v1/stats`);

export const fetchAlerts = (params?: {
  status?: string;
  severity?: string;
  skip?: number;
  limit?: number;
  search?: string;
  asset_id?: string;
  category?: string;
  hours?: number;
  simulation_run_id?: string;
}) => {
  const q = new URLSearchParams();
  if (params?.status) q.set('status', params.status);
  if (params?.severity) q.set('severity', params.severity);
  if (params?.skip !== undefined) q.set('skip', String(params.skip));
  if (params?.search) q.set('search', params.search);
  if (params?.asset_id) q.set('asset_id', params.asset_id);
  if (params?.category) q.set('category', params.category);
  if (params?.hours !== undefined) q.set('hours', String(params.hours));
  if (params?.simulation_run_id) q.set('simulation_run_id', params.simulation_run_id);
  if (params?.limit !== undefined) q.set('limit', String(params.limit));
  return apiFetch<Alert[]>(`${DETECTION_URL}/api/v1/alerts?${q}`);
};

export interface MonitoredApplication {
  application_id: string;
  asset_id: string;
  name: string;
  environment: string;
  alert_count: number;
  open_alert_count: number;
}

export interface MonitoredEvent {
  event_id: string;
  '@timestamp': string;
  asset_id: string;
  category: string;
  operation: string;
  outcome: string;
  simulation_run_id?: string;
}

export const fetchMonitoredApplications = () =>
  apiFetch<MonitoredApplication[]>(`${DETECTION_URL}/api/v1/monitored-applications`);

export interface ApplicationHealth {
  asset_id: string;
  status: 'online' | 'offline';
  pending_telemetry?: number;
  app_url?: string;
}

export const fetchApplicationHealth = () => apiFetch<ApplicationHealth[]>('/api/application-health');

export const fetchMonitoredEvents = (assetId: string, options?: { category?: string; hours?: number; size?: number; simulation_run_id?: string }) => {
  const query = new URLSearchParams({ asset_id: assetId, event_type: 'application', size: String(options?.size ?? 10) });
  if (options?.category) query.set('category', options.category);
  if (options?.hours !== undefined) query.set('hours', String(options.hours));
  if (options?.simulation_run_id) query.set('simulation_run_id', options.simulation_run_id);
  return apiFetch<{ total: number; events: MonitoredEvent[] }>(`/api/monitored-events?${query}`);
};

export const fetchIncidents = (params?: { status?: string; severity?: string; skip?: number; limit?: number; search?: string;
  asset_id?: string; category?: string; hours?: number; simulation_run_id?: string }) => {
  const q = new URLSearchParams();
  if (params?.status) q.set('status', params.status);
  if (params?.severity) q.set('severity', params.severity);
  if (params?.search) q.set('search', params.search);
  if (params?.asset_id) q.set('asset_id', params.asset_id);
  if (params?.category) q.set('category', params.category);
  if (params?.hours !== undefined) q.set('hours', String(params.hours));
  if (params?.simulation_run_id) q.set('simulation_run_id', params.simulation_run_id);
  if (params?.skip !== undefined) q.set('skip', String(params.skip));
  if (params?.limit !== undefined) q.set('limit', String(params.limit));
  return apiFetch<Incident[]>(`${DETECTION_URL}/api/v1/incidents?${q}`);
};

export const fetchRules = (params?: { enabled?: boolean; rule_type?: string }) => {
  const q = new URLSearchParams();
  if (params?.enabled !== undefined) q.set('enabled', String(params.enabled));
  if (params?.rule_type) q.set('rule_type', params.rule_type);
  return apiFetch<DetectionRule[]>(`${DETECTION_URL}/api/v1/rules?${q}`);
};

export const updateRule = (ruleId: string, data: { enabled?: boolean; severity?: string }) =>
  apiFetch<DetectionRule>(`${DETECTION_URL}/api/v1/rules/${ruleId}`, {
    method: 'PATCH',
    body: JSON.stringify(data),
  });

export const analyzeEvent = (event: Record<string, unknown>) =>
  apiFetch<AnalyzeResult>(`${DETECTION_URL}/api/v1/events/analyze`, {
    method: 'POST',
    body: JSON.stringify(event),
  });

// ── Agent Orchestrator ─────────────────────────────────────────────────────────

export const fetchAgentStats = () =>
  apiFetch<AgentStats>(`${AGENT_URL}/stats`);

export const fetchTasks = async (params?: { status?: string; severity?: string; skip?: number; limit?: number; incident_id?: string }) => {
  const q = new URLSearchParams();
  if (params?.status) q.set('status', params.status);
  if (params?.severity) q.set('severity', params.severity);
  if (params?.incident_id) q.set('incident_id', params.incident_id);
  const pageSize = params?.limit ?? 20;
  q.set('page', String(Math.floor((params?.skip ?? 0) / pageSize) + 1));
  q.set('page_size', String(pageSize));
  const data = await apiFetch<AgentTask[] | { tasks: AgentTask[]; total: number }>(`${AGENT_URL}/api/v1/tasks?${q}`);
  return Array.isArray(data) ? data : data.tasks;
};

export const fetchTask = (taskId: string) =>
  apiFetch<AgentTask>(`${AGENT_URL}/api/v1/tasks/${taskId}`);

export type RunStatus = 'queued' | 'running' | 'completed' | 'failed' | 'partial';
export type SimulationConfig = {
  enabled: boolean;
  fixture_version: string;
  targets: Pick<MonitoredApplication, 'application_id' | 'asset_id' | 'name'>[];
  scenarios: { id: string; name: string; description: string }[];
};
export type SimulationRun = {
  id: string;
  application_id: string;
  asset_id: string;
  scenario: string;
  seed: number;
  status: RunStatus;
  generated_count: number;
  accepted_count: number;
  processed_count: number;
  alert_count: number;
  incident_count: number;
  created_at: string;
  finished_at: string | null;
  error: string | null;
  events?: { occurrence_id: string; timestamp: string; category: string; operation: string; outcome: string; event_id: string | null; processed: boolean }[];
  alerts?: { id: string; rule_id: string; severity: string; event_id: string; incident_id: string | null }[];
  incidents?: { id: string; title: string; severity: string; status: string }[];
};
export type SimulationDataset = {
  dataset_id: string;
  version: string;
  created_at: string;
  samples: number;
  class_distribution: Record<string, number>;
  duplicates_removed: number;
};

const SIM = `${DETECTION_URL}/api/v1/simulations`;
export const fetchSimulationConfig = () => apiFetch<SimulationConfig>(`${SIM}/config`);

export interface MLClassMetrics { precision: number; recall: number; f1: number; support: number }
export interface MLComparison {
  labels: string[];
  confusion_matrix: number[][];
  per_class: Record<string, MLClassMetrics>;
}
export interface MLResult extends MLComparison {
  accuracy: number;
  precision: number;
  recall: number;
  f1: number;
  false_positive_rate: number | null;
  latency: { median_ms: number; p95_ms: number; samples: number };
  by_source_class: Record<string, { recall: number; support: number }>;
  classification?: MLComparison;
}
type MLPartition = { rows: number; classes: Record<string, number>; groups: number };
export interface MLReport {
  kind: 'application' | 'public-network';
  model_version: string;
  selected_model: string;
  trained_at: string;
  evaluated_at: string;
  raw_splits: Record<'train' | 'validation' | 'test', MLPartition>;
  splits: Record<'train' | 'validation' | 'test', MLPartition>;
  live_companion: { rows: number; by_application: Record<string, number> } | null;
  results: Record<string, MLResult>;
}
export interface MLEvaluation {
  reports: Record<MLReport['kind'], MLReport | null>;
  shadow_enabled: boolean;
  active_model_version: string | null;
}
export interface MLObservation {
  application_id: string;
  asset_id: string;
  occurrence_id: string;
  event_id: string;
  source_timestamp: string;
  simulation_run_id: string | null;
  model_version: string;
  model_name: string;
  prediction: string;
  anomaly_score: number;
  confidence: number;
  signal: 'none' | 'ml' | 'sigma' | 'combined';
  feature_evidence: Record<string, string | number | null>;
  sigma_alert_ids: string[];
}
const ML = `${DETECTION_URL}/api/v1/ml`;
export const fetchMLEvaluation = () => apiFetch<MLEvaluation>(`${ML}/evaluation`);
export const fetchMLObservations = (applicationId: string) => {
  const params = new URLSearchParams({ limit: '40' });
  if (applicationId) params.set('application_id', applicationId);
  return apiFetch<MLObservation[]>(`${ML}/observations?${params}`);
};
export const fetchSimulationRuns = () => apiFetch<SimulationRun[]>(`${SIM}/runs`);
export const fetchSimulationRun = (id: string) => apiFetch<SimulationRun>(`${SIM}/runs/${encodeURIComponent(id)}`);
export const startSimulation = (application_id: string, scenario: string, seed: number) =>
  apiFetch<{ id: string }>(`${SIM}/runs`, { method: 'POST', body: JSON.stringify({ application_id, scenario, seed }) });
export const fetchSimulationDatasets = () => apiFetch<SimulationDataset[]>(`${SIM}/datasets`);
export const createSimulationDataset = (include_live: boolean, run_ids?: string[]) =>
  apiFetch<SimulationDataset>(`${SIM}/datasets`, { method: 'POST', body: JSON.stringify({ include_live, run_ids }) });
export const simulationExportUrl = (datasetId: string, format: 'jsonl' | 'csv') =>
  `${SIM}/datasets/${encodeURIComponent(datasetId)}/export?format=${format}`;

export const fetchTaskActions = (taskId: string) =>
  apiFetch<ActionLog[]>(`${AGENT_URL}/api/v1/tasks/${taskId}/actions`);

export const approveTask = (taskId: string, data: { notes: string; approved_by?: string }) =>
  apiFetch<AgentTask>(`${AGENT_URL}/api/v1/tasks/${taskId}/approve`, {
    method: 'PATCH',
    body: JSON.stringify({ notes: data.notes }),
  });

export const rejectTask = (taskId: string, data: { notes: string }) =>
  apiFetch<AgentTask>(`${AGENT_URL}/api/v1/tasks/${taskId}/reject`, {
    method: 'PATCH',
    body: JSON.stringify(data),
  });

export const analyzeIncident = (incident: Record<string, unknown>) =>
  apiFetch<AgentTask>(`${AGENT_URL}/api/v1/incidents/analyze`, {
    method: 'POST',
    body: JSON.stringify(incident),
  });

export const fetchPlaybooks = () =>
  apiFetch<Record<string, unknown>[]>(`${AGENT_URL}/api/v1/playbooks`);

// ── Utilities ──────────────────────────────────────────────────────────────────

export function timeAgo(dateStr: string): string {
  const date = new Date(dateStr);
  const now = new Date();
  const diff = Math.floor((now.getTime() - date.getTime()) / 1000);
  if (diff < 60) return `${diff}s ago`;
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
  return `${Math.floor(diff / 86400)}d ago`;
}

export function severityColor(severity: string): string {
  const map: Record<string, string> = {
    critical: '#ff4444',
    high: '#ff8800',
    medium: '#f59e0b',
    low: '#00ff88',
    info: '#00d4ff',
  };
  return map[severity?.toLowerCase()] || '#64748b';
}

export function statusColor(status: string): string {
  const map: Record<string, string> = {
    open: '#ff4444',
    in_progress: '#ff8800',
    investigating: '#ff8800',
    resolved: '#00ff88',
    contained: '#00ff88',
    suppressed: '#64748b',
    closed: '#64748b',
    pending_approval: '#f59e0b',
    approved: '#00d4ff',
    executing: '#a855f7',
    completed: '#00ff88',
    failed: '#ff4444',
    cancelled: '#64748b',
    rejected: '#ff4444',
  };
  return map[status?.toLowerCase()] || '#64748b';
}
