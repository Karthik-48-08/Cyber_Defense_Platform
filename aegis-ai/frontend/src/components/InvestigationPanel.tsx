'use client';

import { useEffect, useState } from 'react';
import { fetchInvestigationReport, investigationCitation, investigationDownload, type InvestigationReport } from '@/lib/api';

const label = (value: string) => value.replaceAll('_', ' ');
const detail = 'break-all font-mono text-xs text-slate-400';

export default function InvestigationPanel({ id }: { id: string }) {
  const [report, setReport] = useState<InvestigationReport | null>();
  const [error, setError] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      try {
        const value = await fetchInvestigationReport(id, controller.signal);
        if (!controller.signal.aborted) { setReport(value); setError(false); }
      } catch {
        if (!controller.signal.aborted) setError(true);
      }
    }
    void load();
    const timer = setInterval(load, 4000);
    return () => { controller.abort(); clearInterval(timer); };
  }, [id]);
  if (!report || report.incident_id !== id) return <p className="text-sm text-slate-400">
    {error ? 'Report API unavailable.' : report === null ? 'No completed investigation report for this incident.' : 'Loading investigation report…'}
  </p>;
  return <section className="space-y-4 text-sm text-slate-300" aria-label="Investigation report">
    <div className="flex justify-between gap-2"><h3 className="font-semibold">Investigation report</h3>
      <a className="text-cyan-300" href={investigationDownload(id)}>Export JSON</a></div>
    <p>Severity · {report.severity ?? 'unverified'} · {report.application_ids.join(', ') || 'Application unverified'}</p>
    {report.simulation_run_id && <a className="text-cyan-300" href={`/simulator?run_id=${report.simulation_run_id}`}>Simulation run</a>}
    <div><h4 className="font-semibold">Chronological security timeline</h4>
      <ol className="mt-2 space-y-2">{report.investigation.timeline?.map(event => <li key={event.id} className="border-l border-slate-700 pl-3">
        <time dateTime={event.timestamp}>{new Date(event.timestamp).toLocaleString()}</time>
        <p>{label(event.operation)} · {label(event.outcome)} · {event.asset_id}</p>
        <p className={detail}>{event.id}</p>
        {Object.entries(event.features).map(([key, count]) => <span key={key} className="mr-3">{label(key)} {count}</span>)}
      </li>)}</ol></div>
    <div><h4 className="font-semibold">Explanation and alert evidence</h4>
      {report.explanation.summary && <p>{report.explanation.summary}</p>}
      <p>{report.explanation.uncertainty}</p>
      {report.explanation.mode && <p className="text-xs text-slate-400">
        {report.explanation.mode === 'model_prioritized' ? `Live model · ${report.explanation.model}` :
          `Deterministic explanation · model ${report.explanation.model_status}`}
      </p>}
      {report.explanation.findings?.map(item => <div key={item.alert_id} className="mt-2">
        <p>{item.statement}</p><p className={detail}>Alert {item.alert_id}</p>
        <p className={detail}>Rule {report.alerts.find(alert => alert.id === item.alert_id)?.rule_id}</p>
        {item.event_id && <p className={detail}>Event {item.event_id}</p>}
      </div>)}
      {report.shadow_scores.length > 0 && <details><summary>Advisory ML evidence</summary>{report.shadow_scores.map(score =>
        <p className={detail} key={score.event_id + score.model_version}>{score.event_id} · {label(score.prediction)} · {(score.anomaly_score * 100).toFixed(1)}% · {score.model_version}</p>)}</details>}
    </div>
    <div><h4 className="font-semibold">Knowledge references</h4>
      {report.knowledge.length === 0 && <p>No references available.</p>}
      {report.knowledge.map(doc => <div className="mt-2" key={doc.id}>
        <a className="text-cyan-300" href={investigationCitation(doc.source)}>{doc.title}</a><p>{doc.excerpt}</p>
      </div>)}</div>
    <div><h4 className="font-semibold">Response recommendation</h4>
      <p className="capitalize">{label(report.response.status)}{report.response.playbook && ` · ${label(report.response.playbook)}`}</p>
      {report.response.approved_at && <p>Approved {new Date(report.response.approved_at).toLocaleString()}</p>}
      {report.response.steps?.map((step, index) => <p key={index}>{label(step.action_type)}</p>)}
      {report.response.actions?.map((action, index) => <p key={index}>{label(action.action_type)} · simulated {action.status}</p>)}
      {report.response.task_id && <a className="text-cyan-300" href={`/tasks?incident_id=${encodeURIComponent(id)}`}>Open response tasks</a>}
    </div>
    {report.limitations.length > 0 && <ul className="list-disc pl-5 text-amber-200">{report.limitations.map((message, index) => <li key={index}>{message}</li>)}</ul>}
  </section>;
}
