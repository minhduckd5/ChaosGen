import React from 'react';
import type { SystemProfile } from '../lib/systemProfiles';

export const SystemProfileSummary: React.FC<{ profile: SystemProfile }> = ({ profile }) => (
  <div className="space-y-1 text-[11px] text-zinc-400" data-testid={`system-profile-${profile.id}`}>
    <div className="flex flex-wrap items-center gap-2">
      <span className="font-semibold text-zinc-200">{profile.name || profile.id}</span>
      <span>{String(profile.architecture || '').replace(/_/g, ' ')}</span>
      <span>{profile.site}</span>
      {profile.calibration === 'provisional' &&
        <span className="rounded border border-recovered-border px-1 text-recovered">provisional thresholds</span>}
    </div>
    <div>Units: {(profile.units || []).join(', ')}</div>
    {!!profile.entry_points?.length && <div>Entry points: {profile.entry_points.join(', ')}</div>}
    <div>Baseline {profile.baseline_hours} h, retention {Math.round((profile.retention_seconds || 0) / 86400)} d</div>
    {!!profile.blind_spots?.length && <ul className="list-disc pl-4 text-recovered">
      {profile.blind_spots.map(line => <li key={line}>{line}</li>)}
    </ul>}
  </div>
);
