import { FlaskConical, Layers, LayoutDashboard, Scale, ScrollText, Settings, Sparkles, Wrench } from 'lucide-react';
import { NavLink } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { api } from '../lib/api';
import { inStage } from '../lib/queueStage';

export function Sidebar() {
  const pending = useQuery({ queryKey: ['pending'], queryFn: api.getPending, refetchInterval: 3000 });
  const host = useQuery({ queryKey: ['host-faults'], queryFn: () => api.listHostFaults(), refetchInterval: 10000, retry: false });
  const hostQueued = host.data?.items.filter(row => row.state === 'queued').length ?? 0;
  const groups = [
    { purpose: 'Analyze', links: [{ to: '/telemetry', label: 'Analyze', icon: Sparkles, color: 'text-cyan-400' }] },
    { purpose: 'Review', links: [{ to: '/', label: 'Overview', icon: LayoutDashboard, color: 'text-cyan-400' }, { to: '/evaluation', label: 'Verdict', icon: Scale, color: 'text-amber-400' }, { to: '/audit', label: 'Audit', icon: ScrollText, color: 'text-emerald-400' }] },
    { purpose: 'Run', links: [{ to: '/catalog', label: 'Catalog', icon: Layers, color: 'text-purple-400' }, { to: '/experiments', label: 'Experiments', icon: FlaskConical, color: 'text-rose-400' }, { to: '/tools', label: 'Tools', icon: Wrench, color: 'text-violet-400' }] },
    { purpose: 'Settings', links: [{ to: '/settings', label: 'Settings', icon: Settings, color: 'text-zinc-400' }] },
  ];
  return <aside className="app-nav" aria-label="Main navigation"><nav>
    {groups.map(group => <div className="nav-group" key={group.purpose}>{group.links.length > 1 && <p>{group.purpose}</p>}
      {group.links.map(link => <NavLink key={link.to} to={link.to} end={link.to === '/'}
        className={({ isActive }) => isActive ? 'nav-link nav-current' : 'nav-link'}><link.icon aria-hidden="true" size={16} className={link.color} /><span>{link.label}</span></NavLink>)}
    </div>)}
    <NavLink to="/telemetry#approvals" className="nav-approvals">Pending approvals <strong>{pending.data ? inStage(pending.data.pending, 'approval').length : '—'}</strong></NavLink>
    <NavLink to="/experiments?tab=queue" className="nav-approvals">Pending queue <strong>{pending.data ? inStage(pending.data.pending, 'queued').length + hostQueued : '—'}</strong></NavLink>
  </nav><p className="nav-footnote">Capstone prototype<br />Review before execution.</p></aside>;
}
