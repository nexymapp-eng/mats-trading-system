'use client';

import { useState, useEffect, useMemo } from 'react';
import { useSupabase } from '@/lib/supabase/context';
import type { AlertWithCategory } from '@/types';
import type { RealtimeChannel } from '@supabase/supabase-js';

export type AlertCategory = 'all' | 'trade' | 'trade_filter' | 'agent_down' | 'circuit_breaker' | 'system' | 'cooldown' | 'risk_management' | 'smart_exit';
export type AlertSeverity = 'all' | 'critical' | 'error' | 'warning' | 'info';

export function useAlerts() {
  const supabase = useSupabase();
  const [alerts, setAlerts] = useState<AlertWithCategory[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<Error | null>(null);
  const [categoryFilter, setCategoryFilter] = useState<AlertCategory>('all');
  const [severityFilter, setSeverityFilter] = useState<AlertSeverity>('all');

  useEffect(() => {
    // Initial fetch - ordered by created_at descending
    const fetchAlerts = async () => {
      try {
        const { data, error: fetchError } = await supabase
          .from('system_alerts')
          .select('*')
          .order('created_at', { ascending: false });

        if (fetchError) throw fetchError;

        if (data) {
          setAlerts(
            data.map((item: Record<string, unknown>) => ({
              id: item.id as string,
              severity: item.severity as 'critical' | 'error' | 'warning' | 'info',
              category: item.category as AlertWithCategory['category'],
              title: (item.title as string) || '',
              message: item.message as string,
              read: item.is_read as boolean,
              telegramSent: (item.telegram_sent as boolean) ?? false,
              createdAt: item.created_at as string,
            }))
          );
        }
      } catch (err) {
        setError(err instanceof Error ? err : new Error('Failed to fetch alerts'));
      } finally {
        setIsLoading(false);
      }
    };

    fetchAlerts();

    // Subscribe to real-time updates
    let channel: RealtimeChannel | undefined;
    try {
      channel = supabase
        .channel('alerts-channel')
        .on(
          'postgres_changes',
          {
            event: 'INSERT',
            schema: 'public',
            table: 'system_alerts',
          },
          (payload) => {
            const data = payload.new as Record<string, unknown>;
            const newAlert: AlertWithCategory = {
              id: data.id as string,
              severity: data.severity as 'critical' | 'error' | 'warning' | 'info',
              category: data.category as AlertWithCategory['category'],
              title: (data.title as string) || '',
              message: data.message as string,
              read: data.is_read as boolean,
              telegramSent: (data.telegram_sent as boolean) ?? false,
              createdAt: data.created_at as string,
            };
            // Dedupe by id: the initial fetch can race with a realtime INSERT
            // for the same row (CODE_REVIEW_FINDINGS 7.7).
            setAlerts((prev) => [
              newAlert,
              ...prev.filter((alert) => alert.id !== newAlert.id),
            ]);
          }
        )
        .subscribe();
    } catch (err) {
      console.error('Subscription error:', err);
    }

    return () => {
      if (channel) {
        supabase.removeChannel(channel);
      }
    };
  }, [supabase]);

  // Auto-dismiss info alerts after 24 hours (frontend only)
  const visibleAlerts = useMemo(() => {
    const cutoff = new Date();
    cutoff.setHours(cutoff.getHours() - 24);
    return alerts.filter((a) => {
      if (a.severity === 'info' && !a.read) {
        const created = new Date(a.createdAt);
        if (created < cutoff) return false;
      }
      return true;
    });
  }, [alerts]);

  // Filtered alerts
  const filteredAlerts = useMemo(() => {
    return visibleAlerts.filter((a) => {
      const categoryMatch = categoryFilter === 'all' || a.category === categoryFilter;
      const severityMatch = severityFilter === 'all' || a.severity === severityFilter;
      return categoryMatch && severityMatch;
    });
  }, [visibleAlerts, categoryFilter, severityFilter]);

  // Mark alert as read
  const markAsRead = async (id: string): Promise<void> => {
    const { error: updateError } = await supabase
      .from('system_alerts')
      .update({ is_read: true })
      .eq('id', id);

    if (updateError) throw updateError;

    setAlerts((prev) =>
      prev.map((alert) => (alert.id === id ? { ...alert, read: true } : alert))
    );
  };

  // Mark all as read
  const markAllAsRead = async (): Promise<void> => {
    const unreadIds = alerts.filter((a) => !a.read).map((a) => a.id);
    if (unreadIds.length === 0) return;

    const { error: updateError } = await supabase
      .from('system_alerts')
      .update({ is_read: true })
      .in('id', unreadIds);

    if (updateError) throw updateError;

    setAlerts((prev) => prev.map((alert) => ({ ...alert, read: true })));
  };

  // Get unread count
  const unreadCount = alerts.filter((a) => !a.read).length;

  // Get alerts by severity
  const criticalCount = alerts.filter((a) => a.severity === 'critical' && !a.read).length;
  const warningCount = alerts.filter((a) => a.severity === 'warning' && !a.read).length;

  // Get trade filter logs (alerts with category='trade_filter')
  const tradeFilterLogs = useMemo(() => {
    return alerts.filter((a) => a.category === 'trade_filter');
  }, [alerts]);

  return {
    alerts: filteredAlerts,
    allAlerts: alerts,
    isLoading,
    error,
    markAsRead,
    markAllAsRead,
    unreadCount,
    criticalCount,
    warningCount,
    categoryFilter,
    setCategoryFilter,
    severityFilter,
    setSeverityFilter,
    tradeFilterLogs,
  };
}