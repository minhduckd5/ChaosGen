import React, { createContext, useContext, useState, ReactNode } from 'react';

export type InfraTargetType = 'all' | 'kubernetes' | 'docker' | 'cloud';

export interface InfraTargetContext {
  id: string;
  type: InfraTargetType;
  label: string;
  endpoint: string;
  environment: 'production' | 'staging' | 'development';
}

export const KNOWN_INFRA_TARGETS: InfraTargetContext[] = [
  {
    id: 'all',
    type: 'all',
    label: 'All Infrastructures',
    endpoint: '*',
    environment: 'production',
  },
  {
    id: 'k8s-prod',
    type: 'kubernetes',
    label: 'k8s://prod-cluster/default',
    endpoint: 'kubeconfig:prod',
    environment: 'production',
  },
  {
    id: 'docker-local',
    type: 'docker',
    label: 'docker://unix-socket',
    endpoint: 'unix:///var/run/docker.sock',
    environment: 'staging',
  },
  {
    id: 'aws-lambda',
    type: 'cloud',
    label: 'cloud://aws-ap-se-1/faas',
    endpoint: 'arn:aws:lambda',
    environment: 'development',
  },
];

interface InfraContextValue {
  activeTarget: InfraTargetContext;
  setActiveTarget: (target: InfraTargetContext) => void;
  isProdTarget: boolean;
}

const InfraContext = createContext<InfraContextValue | undefined>(undefined);

export const InfraProvider: React.FC<{ children: ReactNode }> = ({ children }) => {
  const [activeTarget, setActiveTarget] = useState<InfraTargetContext>(KNOWN_INFRA_TARGETS[0]);

  return (
    <InfraContext.Provider
      value={{
        activeTarget,
        setActiveTarget,
        isProdTarget: activeTarget.environment === 'production',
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
