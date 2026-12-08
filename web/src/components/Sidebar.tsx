import { FlaskConical, Layers, LayoutDashboard, Scale, ScrollText, Settings, Sparkles, Wrench } from 'lucide-react';
import { NavLink } from 'react-router-dom';
import { useQueueState } from '../lib/queue';

export function Sidebar() {
  const queue = useQueueState();
  const groups = [
    { purpose: 'Analyze', links: [{ to: '/telemetry', label: 'Analyze', icon: Sparkles }] },
    { purpose: 'Review', links: [{ to: '/', label: 'Overview', icon: LayoutDashboard }, { to: '/evaluation', label: 'Verdict', icon: Scale }, { to: '/audit', label: 'Audit', icon: ScrollText }] },
    { purpose: 'Run', links: [{ to: '/catalog', label: 'Catalog', icon: Layers }, { to: '/experiments', label: 'Experiments', icon: FlaskConical }, { to: '/tools', label: 'Tools', icon: Wrench }] },
    { purpose: 'Settings', links: [{ to: '/settings', label: 'Settings', icon: Settings }] },
  ];
  return <aside className="app-nav" aria-label="Main navigation"><nav>
    {groups.map(group => <div className="nav-group" key={group.purpose}>{group.links.length > 1 && <p>{group.purpose}</p>}
      {group.links.map(link => <NavLink key={link.to} to={link.to} end={link.to === '/'}
        className={({ isActive }) => isActive ? 'nav-link nav-current' : 'nav-link'}><link.icon aria-hidden="true" size={16} className="nav-icon" /><span>{link.label}</span></NavLink>)}
    </div>)}
    <NavLink to="/telemetry#approvals" className="nav-approvals">Pending approvals <strong>{queue.loaded ? queue.counts.approval : '—'}</strong></NavLink>
    <NavLink to="/experiments?tab=queue" className="nav-approvals">Pending queue <strong>{queue.loaded ? queue.counts.queued : '—'}</strong></NavLink>
  </nav><p className="nav-footnote">Capstone prototype<br />Review before execution.</p></aside>;
}
