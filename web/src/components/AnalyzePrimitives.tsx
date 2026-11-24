import type { ButtonHTMLAttributes, HTMLAttributes, ReactNode } from 'react';

export function Panel(props: HTMLAttributes<HTMLElement>) {
  return <section {...props} className={`ui-panel ${props.className || ''}`} />;
}

export function Button({ variant = 'secondary', ...props }: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: 'primary' | 'secondary' | 'danger' }) {
  const style = { primary: 'ui-button-primary', secondary: 'ui-button-secondary', danger: 'ui-button-danger' }[variant];
  return <button type="button" {...props} className={`ui-button ${style} ${props.className || ''}`} />;
}

export function StateBlock({ title, failed = false, children }: { title: string; failed?: boolean; children?: ReactNode }) {
  return <div className={`ui-state ${failed ? 'ui-state-failed' : ''}`} role={failed ? 'alert' : 'status'}>
    <h3>{title}</h3>{children}
  </div>;
}
