import React, {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useState,
  ReactNode,
} from 'react';
import { useQuery } from '@tanstack/react-query';
import { api } from '../lib/api';
import {
  ALL_CONNECTED,
  InfraTargetContext,
  buildConnectedEnvironments,
} from '../lib/connectedEnvironments';

interface InfraContextValue {
  /** Connect-backed list (always includes All). */
  connectedTargets: InfraTargetContext[];
  activeTarget: InfraTargetContext;
  setActiveTarget: (target: InfraTargetContext) => void;
  settingsLoading: boolean;
}

const InfraContext = createContext<InfraContextValue | undefined>(undefined);

const SESSION_KEY = 'chaosgen.activeConnectedEnvId';

export const InfraProvider: React.FC<{ children: ReactNode }> = ({ children }) => {
  const { data, isLoading } = useQuery({
    queryKey: ['settings'],
    queryFn: api.getSettings,
    refetchInterval: 30000,
  });

  const connectedTargets = useMemo(
    () => buildConnectedEnvironments(data?.settings as Record<string, any>),
    [data?.settings],
  );

  const [activeTarget, setActiveTargetState] = useState<InfraTargetContext>(ALL_CONNECTED);

  useEffect(() => {
    const savedId =
      typeof sessionStorage !== 'undefined' ? sessionStorage.getItem(SESSION_KEY) : null;
    const match = connectedTargets.find((t) => t.id === savedId) || connectedTargets[0];
    setActiveTargetState(match || ALL_CONNECTED);
  }, [connectedTargets]);

  const setActiveTarget = (target: InfraTargetContext) => {
    setActiveTargetState(target);
    try {
      sessionStorage.setItem(SESSION_KEY, target.id);
    } catch {
      /* ignore */
    }
  };

  return (
    <InfraContext.Provider
      value={{
        connectedTargets,
        activeTarget,
        setActiveTarget,
        settingsLoading: isLoading,
      }}
    >
      {children}
    </InfraContext.Provider>
  );
};

export const useInfraContext = (): InfraContextValue => {
  const ctx = useContext(InfraContext);
  if (!ctx) {
    throw new Error('useInfraContext must be used within an InfraProvider');
  }
  return ctx;
};
