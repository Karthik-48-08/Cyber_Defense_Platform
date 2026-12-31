import Image from 'next/image';

const screenshots = new Map([
  ['aegis-demo-store', '/app-previews/field-supply.webp'],
  ['aegis-employee-portal', '/app-previews/employee-portal.webp'],
]);

interface MonitoredAppPreviewProps {
  applicationId: string;
  name: string;
  appUrl?: string;
  expanded?: boolean;
}

export default function MonitoredAppPreview({
  applicationId, name, appUrl, expanded = false,
}: MonitoredAppPreviewProps) {
  const screenshot = screenshots.get(applicationId);
  if (!screenshot && !appUrl) return null;

  return (
    <div className="my-3 space-y-2">
      {appUrl && (
        <a
          className="inline-flex rounded-md border border-cyan-500/40 px-3 py-1.5 text-xs font-medium text-cyan-200 hover:bg-cyan-500/10 focus-visible:outline focus-visible:outline-2 focus-visible:outline-cyan-300"
          href={appUrl}
          target="_blank"
          rel="noopener noreferrer"
        >
          Open {name} in a new tab
        </a>
      )}
      {screenshot && (
        <details className="rounded-lg border border-slate-700/60 bg-slate-950/40" open={expanded}>
          <summary className="cursor-pointer rounded-lg px-3 py-2 text-xs font-medium text-slate-200 focus-visible:outline focus-visible:outline-2 focus-visible:outline-cyan-300">
            {name} preview
          </summary>
          <Image
            className="h-auto w-full rounded-b-lg border-t border-slate-700/60"
            src={screenshot}
            alt={`Screenshot of the ${name} homepage`}
            width={1200}
            height={760}
            unoptimized
          />
        </details>
      )}
    </div>
  );
}
