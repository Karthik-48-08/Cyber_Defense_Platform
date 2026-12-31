'use client';

import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { Suspense, useEffect, useState, type FormEvent } from 'react';
import {
  createSimulationDataset, fetchSimulationConfig, fetchSimulationDatasets, fetchSimulationRun, fetchSimulationRuns,
  fetchTasks, simulationExportUrl, startSimulation, timeAgo,
  type AgentTask, type SimulationConfig, type SimulationDataset, type SimulationRun,
} from '@/lib/api';
import { SeverityBadge } from '@/components';

const names = { queued: 'Queued', running: 'Running', completed: 'Completed', partial: 'Partially processed', failed: 'Failed' };
const field = 'border border-slate-700 rounded bg-slate-950 text-white text-sm px-3 py-2';
const button = 'border border-slate-600 rounded text-sm px-4 py-2 text-cyan-200 hover:border-cyan-500 disabled:opacity-45';
const section = 'glass rounded-xl p-5';
const friendly = (value: string) => value.replaceAll('_', ' ');
const active = (run: SimulationRun) => run.status === 'queued' || run.status === 'running';

function Engine() {
  const router = useRouter();
  const selected = useSearchParams().get('run_id') ?? '';
  const [config, setConfig] = useState<SimulationConfig | null>(null);
  const [target, setTarget] = useState('');
  const [scenario, setScenario] = useState('normal_activity');
  const [seed, setSeed] = useState(1);
  const [runs, setRuns] = useState<SimulationRun[]>([]);
  const [detail, setDetail] = useState<SimulationRun | null>(null);
  const [taskState, setTaskState] = useState<{ run: string; tasks: AgentTask[] | null } | null>(null);
  const [datasets, setDatasets] = useState<SimulationDataset[]>([]);
  const [includeLive, setIncludeLive] = useState(true);
  const [onlySelected, setOnlySelected] = useState(false);
  const [starting, setStarting] = useState(false);
  const [capturing, setCapturing] = useState(false);
  const [error, setError] = useState('');
  const [connection, setConnection] = useState(false);
  const run = detail?.id === selected ? detail : null;
  const tasks = taskState?.run === selected ? taskState.tasks : undefined;

  useEffect(() => {
    let current = true;
    fetchSimulationConfig().then(result => {
      if (current) {
        setConfig(result);
        setTarget(result.targets[0]?.application_id ?? '');
      }
    }).catch(() => { if (current) setConnection(true); });
    return () => { current = false; };
  }, []);

  useEffect(() => {
    if (!config?.enabled) return;
    let current = true;
    let timer: ReturnType<typeof setTimeout>;
    const refresh = async () => {
      try {
        const history = await fetchSimulationRuns();
        if (current) { setRuns(history); setConnection(false); }
      } catch {
        if (current) setConnection(true);
      } finally {
        if (current) timer = setTimeout(refresh, 2500);
      }
    };
    void refresh();
    fetchSimulationDatasets().then(result => { if (current) setDatasets(result); })
      .catch(() => { if (current) setError('Dataset snapshots are temporarily unavailable.'); });
    return () => { current = false; clearTimeout(timer); };
  }, [config?.enabled]);

  useEffect(() => {
    if (!config?.enabled || !selected) return;
    let current = true;
    let timer: ReturnType<typeof setTimeout>;
    const refresh = async () => {
      try {
        const result = await fetchSimulationRun(selected);
        if (!current) return;
        setDetail(result);
        setConnection(false);
        const linked = await Promise.all((result.incidents ?? []).map(incident => fetchTasks({ incident_id: incident.id }))).catch(() => null);
        if (current) setTaskState({ run: selected, tasks: linked?.flat() ?? null });
      } catch {
        if (current) setConnection(true);
      } finally {
        if (current) timer = setTimeout(refresh, 2200);
      }
    };
    void refresh();
    return () => { current = false; clearTimeout(timer); };
  }, [config?.enabled, selected]);

  async function launch(event: FormEvent) {
    event.preventDefault();
    setStarting(true);
    setError('');
    try {
      const result = await startSimulation(target, scenario, seed);
      router.replace('/simulator?run_id=' + encodeURIComponent(result.id));
      setRuns(await fetchSimulationRuns());
    } catch (err) { setError(err.message || 'Could not start the simulation.'); }
    finally { setStarting(false); }
  }

  async function capture() {
    setCapturing(true);
    setError('');
    try {
      const dataset = await createSimulationDataset(includeLive, onlySelected && run ? [run.id] : undefined);
      setDatasets(previous => [dataset, ...previous]);
    } catch (err) { setError(err.message || 'Could not create the dataset snapshot.'); }
    finally { setCapturing(false); }
  }

  function targetName(applicationId: string) {
    return config?.targets.find(item => item.application_id === applicationId)?.name ?? applicationId;
  }
  function scenarioName(id: string) {
    return config?.scenarios.find(item => item.id === id)?.name ?? friendly(id);
  }

  return <div className="space-y-6 text-slate-200">
    <header>
      <h1 className="text-2xl font-bold text-white">Simulation Engine</h1>
      <p className="text-sm text-slate-400 mt-1">Run predefined lab telemetry through the collector and review the resulting evidence.</p>
    </header>
    {connection && <p role="status" className="text-sm text-amber-300">The Simulation Engine is temporarily unavailable.</p>}
    {config?.enabled === false && <p role="status" className="text-sm text-amber-300">Isolated lab mode is off. Set AEGIS_SIMULATION_LAB=1 in the lab Compose profile.</p>}
    {error && <p role="alert" className="text-sm text-red-300 break-words">{error}</p>}
    {config?.enabled && <>
      <form className={section} aria-label="Start simulation" onSubmit={launch}>
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4 items-end">
          <label className="grid gap-1 text-sm">Target application
            <select className={field} value={target} onChange={event => setTarget(event.target.value)}>
              {config.targets.map(item => <option key={item.application_id} value={item.application_id}>{item.name}</option>)}
            </select>
          </label>
          <label className="grid gap-1 text-sm">Scenario
            <select className={field} value={scenario} onChange={event => setScenario(event.target.value)}>
              {config.scenarios.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select>
          </label>
          <label className="grid gap-1 text-sm">Fixture seed
            <input className={field} type="number" required min={0} max={2147483647} step={1} value={seed} onChange={event => setSeed(Number(event.target.value))} />
          </label>
          <button className={button} disabled={starting || !target} type="submit">{starting ? 'Starting…' : 'Start simulation'}</button>
        </div>
        <p className="text-xs text-slate-400 mt-3">{config.scenarios.find(item => item.id === scenario)?.description}</p>
      </form>

      <section className={section} aria-labelledby="simulation-history">
        <h2 className="text-lg font-semibold text-white mb-3" id="simulation-history">Simulation history</h2>
        {runs.length === 0 ? <p className="text-sm text-slate-400">No simulations recorded.</p> : <div className="overflow-x-auto">
          <table className="min-w-[40rem] w-full text-left text-sm">
            <thead className="text-slate-400"><tr>{['Scenario', 'Application', 'Status', 'Processed', 'Alerts', 'Incidents'].map(name => <th scope="col" key={name} className="px-3 py-2">{name}</th>)}</tr></thead>
            <tbody>{runs.map(entry => <tr key={entry.id} className="border-t border-slate-800">
              <td className="px-3 py-2"><Link className="text-cyan-300 hover:underline" aria-current={entry.id === selected ? 'page' : undefined} href={'/simulator?run_id=' + encodeURIComponent(entry.id)}>{scenarioName(entry.scenario)}</Link><small className="block text-slate-400">{timeAgo(entry.created_at)} · {entry.id.slice(0, 8)}</small></td>
              <td className="px-3 py-2">{targetName(entry.application_id)}</td><td className="px-3 py-2">{names[entry.status]}</td>
              <td className="px-3 py-2">{entry.processed_count}/{entry.generated_count}</td><td className="px-3 py-2">{entry.alert_count}</td><td className="px-3 py-2">{entry.incident_count}</td>
            </tr>)}</tbody>
          </table>
        </div>}
      </section>

      {selected && !run && <p role="status" className="text-sm text-slate-400">Loading selected run…</p>}
      {run && <section className={section} aria-labelledby="simulation-summary">
        <div className="flex flex-wrap gap-3 justify-between">
          <div><h2 id="simulation-summary" className="text-lg font-semibold text-white">Run summary</h2>
            <p className="text-sm mt-1">{scenarioName(run.scenario)} · {targetName(run.application_id)} · {names[run.status]}</p>
            <p className="text-xs text-slate-400 break-all mt-1">{run.id} · Seed {run.seed}{run.finished_at ? ' · Finished ' + timeAgo(run.finished_at) : ''}</p></div>
          <div className="flex flex-wrap gap-3 text-sm text-cyan-300">
            {Object.entries({ applications: 'Application security', logs: 'Security logs', alerts: 'Detection alerts', incidents: 'Investigation' }).map(([path, label]) => (
              <Link key={path} href={`/${path}?${new URLSearchParams({ asset_id: run.asset_id, simulation_run_id: run.id })}`}>{label}</Link>
            ))}
          </div>
        </div>
        <div className="mt-4 grid gap-3 grid-cols-2 sm:grid-cols-5" aria-label="Run progress">
          {[['Generated', run.generated_count], ['Accepted', run.accepted_count], ['Processed', run.processed_count], ['Alerts', run.alert_count], ['Incidents', run.incident_count]].map(([name, count]) =>
            <div key={name} className="rounded bg-slate-950 p-3"><p className="text-xs text-slate-400">{name}</p><strong className="text-lg text-white">{count}</strong></div>)}
        </div>
        {run.error && <p role="status" className="text-sm text-amber-300 mt-3">{run.error}.</p>}
        {run.alert_count === 0 && <p className="mt-3 text-sm text-slate-400">{run.status === 'completed' ? 'No alerts detected.' : 'No alerts observed yet.'}</p>}
        <h3 className="font-semibold text-white mt-5 mb-2">Event lineage</h3>
        <div className="overflow-x-auto"><table className="w-full min-w-[44rem] text-left text-xs">
          <thead className="text-slate-400"><tr>{['Operation', 'Outcome', 'Timestamp', 'Occurrence ID', 'Event ID', 'Detection'].map(name => <th scope="col" key={name} className="px-2 py-2">{name}</th>)}</tr></thead>
          <tbody>{run.events?.map(event => <tr className="border-t border-slate-800" key={event.occurrence_id}>
            <td className="px-2 py-2">{friendly(event.operation)}</td><td className="px-2 py-2">{friendly(event.outcome)}</td>
            <td className="px-2 py-2"><time dateTime={event.timestamp}>{new Date(event.timestamp).toLocaleTimeString()}</time></td>
            <td className="px-2 py-2 font-mono break-all">{event.occurrence_id}</td><td className="px-2 py-2 font-mono break-all">{event.event_id ?? 'Awaiting receipt'}</td>
            <td className="px-2 py-2">{event.processed ? 'Processed' : 'Pending'}</td>
          </tr>)}</tbody>
        </table></div>
        <div className="grid gap-4 mt-5 md:grid-cols-3 text-sm">
          <div><h3 className="font-semibold text-white mb-2">Matched alerts</h3>
            <ul className="space-y-2">{run.alerts?.map(alert => <li key={alert.id}><SeverityBadge severity={alert.severity} /> <span title={alert.id}>Alert {alert.id.slice(0, 8)}</span><p className="text-xs break-all text-slate-400">Source {alert.event_id}{alert.incident_id ? ' · Incident ' + alert.incident_id.slice(0, 8) : ''}</p></li>)}</ul>
          </div>
          <div><h3 className="font-semibold text-white mb-2">Correlated incidents</h3>
            <ul className="space-y-2">{run.incidents?.map(incident => <li key={incident.id} title={incident.id}>{incident.title}<p className="text-xs text-slate-400">{incident.id.slice(0, 8)} · {friendly(incident.status)}</p></li>)}</ul>
          </div>
          <div><h3 className="font-semibold text-white mb-2">Agent tasks</h3>
            <p className="text-xs text-slate-400">{tasks === null ? 'Task lookup unavailable.' : !tasks?.length ? 'No linked tasks reported.' : null}</p>
            <ul className="space-y-2">{tasks?.map(task => <li key={task.id} title={task.id}>Task {task.id.slice(0, 8)} · {friendly(task.status)}<p className="text-xs text-slate-400">Incident {task.incident_id.slice(0, 8)}</p></li>)}</ul>
          </div>
        </div>
      </section>}

      <section className={section} aria-labelledby="simulation-datasets">
        <h2 id="simulation-datasets" className="font-semibold text-lg text-white">Dataset snapshots</h2>
        <p className="text-sm text-slate-400 mt-1">Exports include a schema, feature rows, and a separate ground-truth file. Live application samples are unlabeled.</p>
        <div className="flex flex-wrap items-center gap-4 text-sm mt-4">
          <label><input className="mr-2" type="checkbox" checked={includeLive} onChange={event => setIncludeLive(event.target.checked)} />Include recent live activity</label>
          <label><input className="mr-2" type="checkbox" checked={onlySelected} onChange={event => setOnlySelected(event.target.checked)} />Selected run only</label>
          <button className={button} type="button" onClick={capture} disabled={capturing || (onlySelected && (!run || active(run)))}>{capturing ? 'Capturing…' : 'Capture dataset'}</button>
        </div>
        <ul className="space-y-2 mt-4">{datasets.map(dataset => <li className="rounded border border-slate-800 p-3 flex justify-between gap-3 flex-wrap text-sm" key={dataset.dataset_id}>
          <div><strong>{dataset.samples} samples</strong><p className="text-xs text-slate-400 mt-1">{dataset.version} · {timeAgo(dataset.created_at)} · {dataset.dataset_id.slice(0, 8)}</p>
            <p className="text-xs text-slate-400 mt-1">{Object.entries(dataset.class_distribution).map(([name, count]) => friendly(name) + ' ' + count).join(' · ')}</p></div>
          <div className="flex items-center gap-4"><a className="text-cyan-300 hover:underline" href={simulationExportUrl(dataset.dataset_id, 'jsonl')}>Export JSONL</a><a className="text-cyan-300 hover:underline" href={simulationExportUrl(dataset.dataset_id, 'csv')}>Export CSV</a></div>
        </li>)}</ul>
      </section>
    </>}
  </div>;
}

export default function SimulatorPage() {
  return <Suspense fallback={<p className="text-slate-400">Loading Simulation Engine…</p>}><Engine /></Suspense>;
}
