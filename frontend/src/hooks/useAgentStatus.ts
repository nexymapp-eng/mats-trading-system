'use client';

import { useState, useEffect } from 'react';
import { useSupabase } from '@/lib/supabase/context';
import type { AgentStatus, AgentLog } from '@/types';
import type { RealtimeChannel } from '@supabase/supabase-js';

export function useAgentStatus() {
  const supabase = useSupabase();
  const [agents, setAgents] = useState<AgentStatus[]>([]);
  const [logs, setLogs] = useState<AgentLog[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<Error | null>(null);

  useEffect(() => {
    // Initial fetch
    const fetchData = async () => {
      try {
        // Fetch agent status
        const { data: statusData, error: statusError } = await supabase
          .from('agent_status')
          .select('*');

        if (statusError) throw statusError;

        const { data: historyData, error: historyError } = await supabase
          .from('agent_status_history')
          .select('*')
          .order('changed_at', { ascending: false })
          .limit(200);

        if (historyError) throw historyError;

        // Fetch recent logs from app_logs (last 250)
        const { data: logsData, error: logsError } = await supabase
          .from('app_logs')
          .select('*')
          .order('created_at', { ascending: false })
          .limit(250);

        if (logsError) throw logsError;

        // Transform status data
        if (statusData) {
          const historyByAgent = new Map<string, Record<string, unknown>[]>();
          for (const item of historyData || []) {
            const agentName = item.agent_name as string;
            historyByAgent.set(agentName, [...(historyByAgent.get(agentName) || []), item]);
          }
          setAgents(
            statusData.map((item: Record<string, unknown>) => ({
              agentId: item.id as string,
              agentName: item.agent_name as string,
              status: item.status as 'running' | 'stopped' | 'error' | 'degraded',
              lastSeen: item.last_health_check as string,
              uptimeSeconds: 0,
              responseTimeMs: (item.response_time_ms as number) ?? null,
              consecutiveFailures: (item.consecutive_failures as number) ?? null,
              uptimePct: (item.uptime_pct as number) ?? null,
              history: historyByAgent.get(item.agent_name as string) || [],
            }))
          );
        }

        // Transform logs data
        if (logsData) {
          setLogs(
            logsData.map((item: Record<string, unknown>) => ({
              id: item.id as string,
              agentId: item.agent_name as string, // Using agent_name as ID for filtering
              level: ((item.level as string) || 'info').toLowerCase() as 'debug' | 'info' | 'warn' | 'error',
              message: item.message as string,
              timestamp: item.created_at as string,
            }))
          );
        }
      } catch (err) {
        setError(err instanceof Error ? err : new Error('Failed to fetch agent data'));
      } finally {
        setIsLoading(false);
      }
    };

    fetchData();

    // Subscribe to agent_status changes
    let statusChannel: RealtimeChannel | undefined;
    let logsChannel: RealtimeChannel | undefined;
    
    try {
      statusChannel = supabase
        .channel('agent-status-channel')
        .on(
          'postgres_changes',
          {
            event: '*',
            schema: 'public',
            table: 'agent_status',
          },
          (payload) => {
            const data = payload.new as Record<string, unknown>;

            if (payload.eventType === 'INSERT' || payload.eventType === 'UPDATE') {
              const agent: AgentStatus = {
                agentId: data.id as string,
                agentName: data.agent_name as string,
                status: data.status as 'running' | 'stopped' | 'error' | 'degraded',
                lastSeen: data.last_health_check as string,
                uptimeSeconds: 0,
                responseTimeMs: (data.response_time_ms as number) ?? null,
                consecutiveFailures: (data.consecutive_failures as number) ?? null,
                uptimePct: (data.uptime_pct as number) ?? null,
              };
              setAgents((prev) => {
                const exists = prev.findIndex((a) => a.agentId === agent.agentId);
                if (exists >= 0) {
                  const updated = [...prev];
                  updated[exists] = agent;
                  return updated;
                }
                return [...prev, agent];
              });
            }
          }
        )
        .subscribe();

      // Subscribe to app_logs changes
      logsChannel = supabase
        .channel('app-logs-channel')
        .on(
          'postgres_changes',
          {
            event: 'INSERT',
            schema: 'public',
            table: 'app_logs',
          },
          (payload) => {
            const data = payload.new as Record<string, unknown>;
            const newLog: AgentLog = {
              id: data.id as string,
              agentId: data.agent_name as string,
              level: ((data.level as string) || 'info').toLowerCase() as 'debug' | 'info' | 'warn' | 'error',
              message: data.message as string,
              timestamp: data.created_at as string,
            };
            setLogs((prev) => [newLog, ...prev].slice(0, 250));
          }
        )
        .subscribe();
    } catch (err) {
      console.error('Subscription error:', err);
    }

    return () => {
      if (statusChannel) {
        supabase.removeChannel(statusChannel);
      }
      if (logsChannel) {
        supabase.removeChannel(logsChannel);
      }
    };
  }, [supabase]);

  // Get logs for a specific agent (last 50 entries)
  const getAgentLogs = (agentName: string): AgentLog[] => {
    return logs.filter((log) => log.agentId === agentName).slice(0, 50);
  };

  return {
    agents,
    logs,
    getAgentLogs,
    isLoading,
    error,
  };
}
