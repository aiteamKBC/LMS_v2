import { ToastContext, useToast, useToastOptional, type ToastType, type ToastItem, type ToastContextValue, type ToastExtras } from './useToast.helpers';
export type { ToastType, ToastItem, ToastAction, ToastExtras } from './useToast.helpers';
import { createContext, useContext, useState, useCallback, useMemo, type ReactNode } from 'react';

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<ToastItem[]>([]);

  const dismiss = useCallback((id: string) => {
    setToasts(prev => prev.filter(t => t.id !== id));
  }, []);

  const toast = useCallback((opts: Omit<ToastItem, 'id'>) => {
    const id = `toast-${Date.now()}-${Math.random().toString(36).slice(2)}`;
    // A toast with a follow-up button stays long enough to reach it.
    const item: ToastItem = { ...opts, id, duration: opts.duration ?? (opts.action ? 8000 : 4000) };
    setToasts(prev => [...prev, item]);
    if (item.duration && item.duration > 0) {
      setTimeout(() => dismiss(id), item.duration);
    }
  }, [dismiss]);

  const success = useCallback((title: string, message?: string, extras?: ToastExtras) => toast({ type: 'success', title, message, ...extras }), [toast]);
  const error = useCallback((title: string, message?: string, extras?: ToastExtras) => toast({ type: 'error', title, message, ...extras }), [toast]);
  const warning = useCallback((title: string, message?: string, extras?: ToastExtras) => toast({ type: 'warning', title, message, ...extras }), [toast]);
  const info = useCallback((title: string, message?: string, extras?: ToastExtras) => toast({ type: 'info', title, message, ...extras }), [toast]);

  const value = useMemo<ToastContextValue>(() => ({
    toasts, toast, success, error, warning, info, dismiss,
  }), [toasts, toast, success, error, warning, info, dismiss]);

  return <ToastContext.Provider value={value}>{children}</ToastContext.Provider>;
}
