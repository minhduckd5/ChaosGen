import React from 'react';
import { Link } from 'react-router-dom';

export type AnalysisOptionsState = {
  generateScenarios: boolean;
  skipGatekeeper: boolean;
  modelPath: string;
  showAdvanced: boolean;
  clusteringMode: 'auto' | 'fixed';
  nClusters: number;
  zscoreThreshold: number;
  contamination: number;
  rollingWindowSeconds: number;
  resampleStepSeconds: number;
  weightConfidence: number;
  weightHistorical: number;
  weightCoverage: number;
  weightSafety: number;
  maxAffectedNodes: number;
  blockedNamespaces: string;
};

import type { LiveModel } from '../lib/analyzeTelemetryJob';

type Props = {
  value: AnalysisOptionsState;
  onChange: (next: AnalysisOptionsState) => void;
  mlModels: LiveModel[];
  llmProvider: string;
  llmModel: string;
  onTestLlm?: () => void;
  testingLlm?: boolean;
  llmTestMsg?: string | null;
};

/** Legacy AdvisorView "Analysis options" — compact web layout. */
export const TelemetryAnalysisOptions: React.FC<Props> = ({
  value,
  onChange,
  mlModels,
  llmProvider,
  llmModel,
  onTestLlm,
  testingLlm,
  llmTestMsg,
}) => {
  const patch = (partial: Partial<AnalysisOptionsState>) => onChange({ ...value, ...partial });

  const rawSum =
    value.weightConfidence +
    value.weightHistorical +
    value.weightCoverage +
    value.weightSafety;
  const pct = (raw: number) => (rawSum > 0 ? Math.round((raw / rawSum) * 100) : 0);

  return (
    <div
      className="rounded-lg border border-industrial-800 bg-industrial-900 p-4 font-mono text-xs space-y-3"
      data-testid="telemetry-analysis-options"
    >
      <div>
        <div className="font-semibold uppercase tracking-wider text-zinc-200">Analysis options</div>
        <p className="text-[11px] text-zinc-500 mt-0.5">
          Choose scenario generation, noise filtering, and anomaly model settings.
        </p>
      </div>

      <div className="grid md:grid-cols-2 gap-3">
        <label className="flex items-start gap-2 text-zinc-300">
          <input
            type="checkbox"
            className="mt-0.5"
            checked={value.generateScenarios}
            onChange={(e) => patch({ generateScenarios: e.target.checked })}
            data-testid="opt-generate-scenarios"
          />
          <span>Generate chaos scenarios after anomaly detection</span>
        </label>
        <label className="flex items-start gap-2 text-zinc-300">
          <input
            type="checkbox"
            className="mt-0.5"
            checked={value.skipGatekeeper}
            onChange={(e) => patch({ skipGatekeeper: e.target.checked })}
            data-testid="opt-skip-gatekeeper"
          />
          <span>Skip gatekeeper (debug — bypass noise filter)</span>
        </label>
      </div>

      <div className="grid md:grid-cols-2 gap-3">
        <div data-testid="telemetry-active-llm-block">
          <div className="text-zinc-500 mb-1">LLM (Settings → AI)</div>
          <div className="rounded border border-industrial-700 bg-industrial-950 px-2 py-1.5 text-zinc-200">
            {llmProvider}
            {llmModel ? ` / ${llmModel}` : ''}
          </div>
          <Link to="/settings" className="text-cyan-400 text-[11px] hover:underline mt-1 inline-block">
            Settings → AI
          </Link>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <label className="flex items-center gap-2 text-zinc-300">
          <input
            type="checkbox"
            checked={value.showAdvanced}
            onChange={(e) => patch({ showAdvanced: e.target.checked })}
            data-testid="opt-show-advanced"
          />
          Show Advanced / Developer Options
        </label>
        {onTestLlm ? (
          <button
            type="button"
            onClick={onTestLlm}
            disabled={testingLlm}
            className="rounded border border-industrial-700 px-2 py-1 text-cyan-300 disabled:opacity-50"
          >
            {testingLlm ? 'Testing…' : 'Test LLM connection'}
          </button>
        ) : null}
        {llmTestMsg ? <span className="text-zinc-400">{llmTestMsg}</span> : null}
      </div>

      {value.showAdvanced ? (
        <div
          className="rounded border border-industrial-800 bg-industrial-950/60 p-3 space-y-3"
          data-testid="opt-advanced-panel"
        >
          <label className="block text-zinc-500">
            ML Model override
            <select data-testid="opt-ml-model" value={value.modelPath}
              onChange={(e) => patch({ modelPath: e.target.value })}
              className="mt-1 w-full rounded border border-industrial-700 bg-industrial-950 px-2 py-1.5 text-zinc-200">
              <option value="">Use configured default (fits on this run if none)</option>
              {value.modelPath && !mlModels.some(model => model.path === value.modelPath) &&
                <option value={value.modelPath} disabled>Previous override unavailable</option>}
              <optgroup label="Candidate">
                {mlModels.some(model => model.group === 'candidate') ? mlModels.filter(model => model.group === 'candidate').map(model => (
                  <option key={model.path} value={model.path}>{model.label}</option>
                )) : <option disabled>No candidates available</option>}
              </optgroup>
              <optgroup label="Research only">
                {mlModels.filter(model => model.path && model.group !== 'candidate').map(model => (
                  <option key={model.path} value={model.path} disabled>
                    {model.label} — {model.reason || 'Compatibility metadata unavailable'}
                  </option>
                ))}
              </optgroup>
            </select>
            <span className="mt-1 block">An override uses a saved model. With no default, the run fits an exploratory detector on its own telemetry.</span>
          </label>
          <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-3">
            <fieldset className="space-y-1">
              <legend className="text-zinc-500">Cluster Mode (K)</legend>
              <label className="flex items-center gap-2 text-zinc-300">
                <input
                  type="radio"
                  checked={value.clusteringMode === 'auto'}
                  onChange={() => patch({ clusteringMode: 'auto' })}
                />
                Auto K (Silhouette)
              </label>
              <label className="flex items-center gap-2 text-zinc-300">
                <input
                  type="radio"
                  checked={value.clusteringMode === 'fixed'}
                  onChange={() => patch({ clusteringMode: 'fixed' })}
                />
                Custom K
                <input
                  type="number"
                  min={1}
                  max={20}
                  disabled={value.clusteringMode !== 'fixed'}
                  value={value.nClusters}
                  onChange={(e) => patch({ nClusters: Number(e.target.value) || 5 })}
                  className="w-14 rounded border border-industrial-700 bg-industrial-900 px-1 py-0.5 disabled:opacity-40"
                />
              </label>
            </fieldset>

            <label className="block text-zinc-500">
              Z-Score Threshold
              <input
                type="number"
                step={0.1}
                min={0.5}
                max={10}
                value={value.zscoreThreshold}
                onChange={(e) => patch({ zscoreThreshold: Number(e.target.value) })}
                className="mt-1 w-full rounded border border-industrial-700 bg-industrial-900 px-2 py-1 text-zinc-200"
              />
            </label>
            <label className="block text-zinc-500">
              iForest Contamination
              <input
                type="number"
                step={0.01}
                min={0.01}
                max={0.49}
                value={value.contamination}
                onChange={(e) => patch({ contamination: Number(e.target.value) })}
                className="mt-1 w-full rounded border border-industrial-700 bg-industrial-900 px-2 py-1 text-zinc-200"
              />
            </label>
            <label className="block text-zinc-500">
              Rolling Window (s)
              <input
                type="number"
                min={30}
                max={3600}
                value={value.rollingWindowSeconds}
                onChange={(e) => patch({ rollingWindowSeconds: Number(e.target.value) })}
                className="mt-1 w-full rounded border border-industrial-700 bg-industrial-900 px-2 py-1 text-zinc-200"
              />
            </label>
            <label className="block text-zinc-500">
              Resample Step (s)
              <input
                type="number"
                min={10}
                max={1800}
                value={value.resampleStepSeconds}
                onChange={(e) => patch({ resampleStepSeconds: Number(e.target.value) })}
                className="mt-1 w-full rounded border border-industrial-700 bg-industrial-900 px-2 py-1 text-zinc-200"
              />
            </label>
            <label className="block text-zinc-500">
              Max Affected Nodes
              <input
                type="number"
                min={1}
                max={50}
                value={value.maxAffectedNodes}
                onChange={(e) => patch({ maxAffectedNodes: Number(e.target.value) })}
                className="mt-1 w-full rounded border border-industrial-700 bg-industrial-900 px-2 py-1 text-zinc-200"
              />
            </label>
          </div>

          <div className="grid sm:grid-cols-2 gap-3">
            {(
              [
                ['weightConfidence', 'Weight LLM Confidence', value.weightConfidence],
                ['weightHistorical', 'Weight Hist Recurrence', value.weightHistorical],
                ['weightCoverage', 'Weight Metric Coverage', value.weightCoverage],
                ['weightSafety', 'Weight Blast Radius', value.weightSafety],
              ] as const
            ).map(([key, label, raw]) => (
              <label key={key} className="block text-zinc-500">
                {label}
                <div className="flex items-center gap-2 mt-1">
                  <input
                    type="range"
                    min={0}
                    max={100}
                    value={raw}
                    onChange={(e) => patch({ [key]: Number(e.target.value) } as Partial<AnalysisOptionsState>)}
                    className="flex-1"
                  />
                  <span className="text-zinc-400 w-24 text-right">
                    Raw: {raw} ({pct(raw)}%)
                  </span>
                </div>
              </label>
            ))}
          </div>

          <label className="block text-zinc-500">
            Blocked Namespaces
            <input
              type="text"
              value={value.blockedNamespaces}
              onChange={(e) => patch({ blockedNamespaces: e.target.value })}
              className="mt-1 w-full rounded border border-industrial-700 bg-industrial-900 px-2 py-1 text-zinc-200"
              placeholder="kube-system, monitoring"
            />
          </label>
        </div>
      ) : null}
    </div>
  );
};
