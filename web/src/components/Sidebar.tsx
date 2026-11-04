import { NavLink } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { api } from '../lib/api';

export function Sidebar() {
  const pending = useQuery({ queryKey: ['pending'], queryFn: api.getPending, refetchInterval: 3000 });
  const groups = [
    { purpose: 'Analyze', links: [{ to: '/telemetry', label: 'Analyze' }] },
    { purpose: 'Review', links: [{ to: '/', label: 'Overview' }, { to: '/audit', label: 'Audit' }] },
    { purpose: 'Run', links: [{ to: '/experiments', label: 'Experiments' }] },
    { purpose: 'Settings', links: [{ to: '/settings', label: 'Settings' }] },
  ];
  return <aside className="app-nav" aria-label="Main navigation"><nav>
    {groups.map(group => <div className="nav-group" key={group.purpose}>{group.links.length > 1 && <p>{group.purpose}</p>}
      {group.links.map(link => <NavLink key={link.to} to={link.to} end={link.to === '/'}
        className={({ isActive }) => isActive ? 'nav-link nav-current' : 'nav-link'}>{link.label}</NavLink>)}
    </div>)}
    <NavLink to="/experiments?tab=approvals" className="nav-approvals">Pending approvals <strong>{pending.data?.count ?? '—'}</strong></NavLink>
  </nav><p className="nav-footnote">Capstone prototype<br />Review before execution.</p></aside>;
}
