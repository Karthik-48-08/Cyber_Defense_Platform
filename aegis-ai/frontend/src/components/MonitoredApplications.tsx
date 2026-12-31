'use client';

import Link from 'next/link';
import { useEffect, useState } from 'react';
import MonitoredAppPreview from './MonitoredAppPreview';
import { fetchApplicationHealth, fetchMonitoredApplications, fetchMonitoredEvents, timeAgo,
  type ApplicationHealth, type MonitoredApplication, type MonitoredEvent } from '@/lib/api';

type ApplicationActivity = MonitoredApplication & { events: MonitoredEvent[] | null; health?: ApplicationHealth };

export default function MonitoredApplications() {
  const [applications, setApplications] = useState<ApplicationActivity[]>([]);

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    const refresh = async () => {
      try {
        const [registry, health] = await Promise.all([fetchMonitoredApplications(), fetchApplicationHealth().catch(() => [])]);
        const activity = await Promise.all(registry.map(async (app) => {
          const result = await fetchMonitoredEvents(app.asset_id).catch(() => null);
          return { ...app, events: result?.events ?? null, health: health.find(item => item.asset_id === app.asset_id) };
        }));
        if (active) setApplications(activity);
      } catch {
        // A registry outage does not interrupt the other dashboard panels.
      } finally {
        if (active) timer = setTimeout(refresh, 10000);
      }
    };
    void refresh();
    return () => { active = false; clearTimeout(timer); };
  }, []);

  if (!applications.length) return null;

  return (
    <section className="glass rounded-xl p-5" aria-labelledby="monitored-applications">
      <div className="flex items-center justify-between gap-3 mb-4">
        <h2 id="monitored-applications" className="text-sm font-semibold text-white">Monitored applications</h2>
        <Link className="text-sm text-cyan-300 hover:underline" href="/applications">View application security</Link>
      </div>
      {applications.map(app => (
        <article key={app.asset_id} className="border-t border-slate-700/50 py-3">
          <div className="flex flex-wrap gap-3 justify-between items-start mb-3">
            <div>
              <h3 className="text-sm font-medium text-white"><Link className="hover:underline" href={`/applications?asset_id=${encodeURIComponent(app.asset_id)}`}>{app.name}</Link></h3>
              <p className="text-xs text-slate-400 break-all">{app.asset_id} · {app.environment}</p>
              <p className={`text-xs mt-1 ${app.health?.status === 'online' ? 'text-emerald-300' : 'text-amber-300'}`}>
                {app.health?.status === 'online' ? 'Online' : app.health?.status === 'offline' ? 'Offline' : 'Availability unknown'}
              </p>
            </div>
            <Link className="text-sm text-cyan-300 hover:underline" href={`/alerts?asset_id=${encodeURIComponent(app.asset_id)}`}>
              {app.alert_count} {app.alert_count === 1 ? 'alert' : 'alerts'}
            </Link>
          </div>
          <MonitoredAppPreview applicationId={app.application_id} name={app.name} appUrl={app.health?.app_url} />
          {app.events?.length ? (
            <ul className="grid gap-2 text-xs text-slate-300 sm:grid-cols-2">
              {app.events.map(event => (
                <li key={event.event_id} className="flex flex-wrap justify-between gap-2 bg-slate-900/50 rounded px-3 py-2">
                  <span>{event.operation.replaceAll('_', ' ')} · {event.outcome.replaceAll('_', ' ')}
                    {event.simulation_run_id && <Link className="ml-2 text-cyan-300" href={`/simulator?run_id=${encodeURIComponent(event.simulation_run_id)}`}>Lab</Link>}
                  </span>
                  <time className="text-slate-400" dateTime={event['@timestamp']}>{timeAgo(event['@timestamp'])}</time>
                </li>
              ))}
            </ul>
          ) : <p className="text-xs text-slate-400">{app.events === null ? 'Event search unavailable' : 'No events in the last 24 hours'}</p>}
        </article>
      ))}
    </section>
  );
}
