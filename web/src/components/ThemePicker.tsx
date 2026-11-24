import React, { useState } from 'react';
import { Check } from 'lucide-react';
import { applyTheme, readTheme, THEMES, type ThemeId } from '../theme/theme';

const SWATCH: Record<ThemeId, { page: string; surface: string; accent: string }> = {
  claude: { page: '#faf9f5', surface: '#ffffff', accent: '#c96442' },
  'claude-dark': { page: '#262624', surface: '#30302e', accent: '#d97757' },
  industrial: { page: '#090a0f', surface: '#0e1117', accent: '#22d3ee' },
};

export const ThemePicker: React.FC = () => {
  const [theme, setTheme] = useState<ThemeId>(() => readTheme());

  const select = (next: ThemeId) => {
    applyTheme(next);
    setTheme(next);
  };

  return (
    <fieldset className="space-y-3">
      <legend className="text-sm font-semibold text-zinc-200 uppercase tracking-wider">
        Appearance
      </legend>
      <p className="text-[11px] text-zinc-500">
        Browser-local only. This does not write orchestrator settings.
      </p>
      <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
        {THEMES.map((option) => {
          const selected = theme === option.id;
          const swatch = SWATCH[option.id];
          return (
            <label
              key={option.id}
              className={`cursor-pointer rounded-lg border p-3 transition ${
                selected
                  ? 'border-cyan-600 bg-cyan-950/40'
                  : 'border-industrial-800 bg-industrial-950 hover:border-industrial-700'
              }`}
            >
              <input
                type="radio"
                name="ui-theme"
                value={option.id}
                checked={selected}
                onChange={() => select(option.id)}
                className="sr-only"
              />
              <div className="mb-3 flex h-10 overflow-hidden rounded border border-industrial-800">
                <span className="w-1/2" style={{ backgroundColor: swatch.page }} />
                <span className="w-1/4" style={{ backgroundColor: swatch.surface }} />
                <span className="w-1/4" style={{ backgroundColor: swatch.accent }} />
              </div>
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold text-zinc-100">{option.label}</span>
                {selected && <Check className="h-3.5 w-3.5 text-cyan-400" aria-hidden="true" />}
              </div>
              <p className="mt-1 text-[11px] text-zinc-400">{option.description}</p>
            </label>
          );
        })}
      </div>
    </fieldset>
  );
};
