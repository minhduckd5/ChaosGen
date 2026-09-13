import React, { useState } from 'react';
import { Outlet, useLocation } from 'react-router-dom';
import { TopBar } from './TopBar';
import { Sidebar } from './Sidebar';
import { EventDrawer } from './EventDrawer';
import { AIChatDrawer } from './AIChatDrawer';
import { QueryErrorBoundary } from './QueryErrorBoundary';
import { useEventStream } from '../hooks/useEventStream';

export const AppShell: React.FC = () => {
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [chatOpen, setChatOpen] = useState(false);
  const location = useLocation();
  const { connected, sseStatus, events, clearEvents } = useEventStream();

  return (
    <div className="flex flex-col h-screen bg-industrial-950 text-zinc-100 font-sans overflow-hidden">
      <TopBar
        onToggleDrawer={() => setDrawerOpen(!drawerOpen)}
        onToggleChat={() => setChatOpen(!chatOpen)}
        streamConnected={connected}
        sseStatus={sseStatus}
        drawerOpen={drawerOpen}
        chatOpen={chatOpen}
      />

      <div className="flex flex-1 overflow-hidden">
        <Sidebar />

        <main className="flex-1 overflow-y-auto bg-industrial-950">
          <QueryErrorBoundary resetKey={location.pathname}>
            <Outlet />
          </QueryErrorBoundary>
        </main>

        <AIChatDrawer open={chatOpen} onClose={() => setChatOpen(false)} />

        <EventDrawer
          open={drawerOpen}
          onClose={() => setDrawerOpen(false)}
          events={events}
          onClear={clearEvents}
          connected={connected}
        />
      </div>
    </div>
  );
};
