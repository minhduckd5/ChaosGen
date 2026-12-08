const channel = (name) => `rgb(var(${name}) / <alpha-value>)`;

// text-survived, bg-survived-muted, border-survived-border, bg-survived-solid, text-survived-on, ...
const statusRole = (role) => ({
  DEFAULT: channel(`--s-${role}-fg`),
  muted: channel(`--s-${role}-bg`),
  border: channel(`--s-${role}-border`),
  solid: channel(`--s-${role}-solid`),
  on: channel(`--s-${role}-on`),
});

/** @type {import('tailwindcss').Config} */
export default {
  content: [
    "./index.html",
    "./src/**/*.{js,ts,jsx,tsx}",
  ],
  theme: {
    extend: {
      colors: {
        // MODIFIED: palette channels follow html[data-theme] in src/theme/tokens.css
        ink: 'rgb(var(--c-ink) / <alpha-value>)',
        // text on the solid accent (cyan-600): white on terracotta, dark on Industrial's bright cyan
        'accent-on': channel('--c-accent-on'),
        scrim: 'rgb(var(--c-scrim) / <alpha-value>)',
        industrial: {
          950: 'rgb(var(--c-industrial-950) / <alpha-value>)',
          900: 'rgb(var(--c-industrial-900) / <alpha-value>)',
          850: 'rgb(var(--c-industrial-850) / <alpha-value>)',
          800: 'rgb(var(--c-industrial-800) / <alpha-value>)',
          700: 'rgb(var(--c-industrial-700) / <alpha-value>)',
          600: 'rgb(var(--c-industrial-600) / <alpha-value>)',
          500: 'rgb(var(--c-industrial-500) / <alpha-value>)',
        },
        zinc: {
          100: 'rgb(var(--c-zinc-100) / <alpha-value>)',
          200: 'rgb(var(--c-zinc-200) / <alpha-value>)',
          300: 'rgb(var(--c-zinc-300) / <alpha-value>)',
          400: 'rgb(var(--c-zinc-400) / <alpha-value>)',
          500: 'rgb(var(--c-zinc-500) / <alpha-value>)',
          600: 'rgb(var(--c-zinc-600) / <alpha-value>)',
          700: 'rgb(var(--c-zinc-700) / <alpha-value>)',
          800: 'rgb(var(--c-zinc-800) / <alpha-value>)',
          900: 'rgb(var(--c-zinc-900) / <alpha-value>)',
        },
        cyan: {
          200: 'rgb(var(--c-cyan-200) / <alpha-value>)',
          300: 'rgb(var(--c-cyan-300) / <alpha-value>)',
          400: 'rgb(var(--c-cyan-400) / <alpha-value>)',
          500: 'rgb(var(--c-cyan-500) / <alpha-value>)',
          600: 'rgb(var(--c-cyan-600) / <alpha-value>)',
          700: 'rgb(var(--c-cyan-700) / <alpha-value>)',
          800: 'rgb(var(--c-cyan-800) / <alpha-value>)',
          900: 'rgb(var(--c-cyan-900) / <alpha-value>)',
          950: 'rgb(var(--c-cyan-950) / <alpha-value>)',
        },
        emerald: {
          300: 'rgb(var(--c-emerald-300) / <alpha-value>)',
          400: 'rgb(var(--c-emerald-400) / <alpha-value>)',
          500: 'rgb(var(--c-emerald-500) / <alpha-value>)',
          600: 'rgb(var(--c-emerald-600) / <alpha-value>)',
          700: 'rgb(var(--c-emerald-700) / <alpha-value>)',
          800: 'rgb(var(--c-emerald-800) / <alpha-value>)',
          900: 'rgb(var(--c-emerald-900) / <alpha-value>)',
          950: 'rgb(var(--c-emerald-950) / <alpha-value>)',
        },
        rose: {
          100: 'rgb(var(--c-rose-100) / <alpha-value>)',
          200: 'rgb(var(--c-rose-200) / <alpha-value>)',
          300: 'rgb(var(--c-rose-300) / <alpha-value>)',
          400: 'rgb(var(--c-rose-400) / <alpha-value>)',
          500: 'rgb(var(--c-rose-500) / <alpha-value>)',
          600: 'rgb(var(--c-rose-600) / <alpha-value>)',
          700: 'rgb(var(--c-rose-700) / <alpha-value>)',
          800: 'rgb(var(--c-rose-800) / <alpha-value>)',
          900: 'rgb(var(--c-rose-900) / <alpha-value>)',
          950: 'rgb(var(--c-rose-950) / <alpha-value>)',
        },
        amber: {
          200: 'rgb(var(--c-amber-200) / <alpha-value>)',
          300: 'rgb(var(--c-amber-300) / <alpha-value>)',
          400: 'rgb(var(--c-amber-400) / <alpha-value>)',
          500: 'rgb(var(--c-amber-500) / <alpha-value>)',
          600: 'rgb(var(--c-amber-600) / <alpha-value>)',
          700: 'rgb(var(--c-amber-600) / <alpha-value>)',
          800: 'rgb(var(--c-amber-800) / <alpha-value>)',
          900: 'rgb(var(--c-amber-900) / <alpha-value>)',
          950: 'rgb(var(--c-amber-950) / <alpha-value>)',
        },
        blue: {
          300: 'rgb(var(--c-blue-300) / <alpha-value>)',
          400: 'rgb(var(--c-blue-400) / <alpha-value>)',
          700: 'rgb(var(--c-blue-700) / <alpha-value>)',
          800: 'rgb(var(--c-blue-800) / <alpha-value>)',
          950: 'rgb(var(--c-blue-950) / <alpha-value>)',
        },
        red: {
          200: 'rgb(var(--c-red-200) / <alpha-value>)',
          300: 'rgb(var(--c-red-300) / <alpha-value>)',
          500: 'rgb(var(--c-red-500) / <alpha-value>)',
          700: 'rgb(var(--c-red-700) / <alpha-value>)',
          800: 'rgb(var(--c-red-800) / <alpha-value>)',
          950: 'rgb(var(--c-red-950) / <alpha-value>)',
        },
        // past tense on purpose: a colour named "collapse" would hijack Tailwind's border-collapse
        survived: statusRole('survived'),
        recovered: statusRole('recovered'),
        collapsed: statusRole('collapsed'),
        running: statusRole('running'),
        pending: statusRole('pending'),
        neutral: statusRole('neutral'),
      },
      fontFamily: {
        mono: ['JetBrains Mono', 'Fira Code', 'Menlo', 'Monaco', 'Courier New', 'monospace'],
        sans: ['Inter', '-apple-system', 'BlinkMacSystemFont', 'Segoe UI', 'Roboto', 'sans-serif'],
      },
      // Type scale: prose in sans, identifiers and numbers in mono (font is chosen per use, not here).
      fontSize: {
        display: ['1.5rem', { lineHeight: '2rem', fontWeight: '600' }],
        title: ['1.125rem', { lineHeight: '1.625rem', fontWeight: '600' }],
        section: ['0.875rem', { lineHeight: '1.25rem', fontWeight: '600' }],
        body: ['0.875rem', { lineHeight: '1.375rem' }],
        caption: ['0.75rem', { lineHeight: '1.125rem' }],
        metric: ['1.75rem', { lineHeight: '2rem', fontWeight: '600' }],
      },
      borderRadius: {
        control: '6px',
        card: '10px',
      },
      boxShadow: {
        e1: 'var(--shadow-e1)',
        e2: 'var(--shadow-e2)',
        e3: 'var(--shadow-e3)',
      },
    },
  },
  plugins: [],
}
