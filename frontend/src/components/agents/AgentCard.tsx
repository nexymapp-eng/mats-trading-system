'use client';

import type { AgentStatus } from '@/types';
import { formatRelativeTime } from '@/lib/utils/format';
import { Badge } from '@/components/ui/Badge';
import { StaleWarning } from './StaleWarning';

interface AgentCardProps {
  agent: AgentStatus;
  onViewLogs?: () => void;
}

export function AgentCard({ agent, onViewLogs }: AgentCardProps) {
  const isStale = agent.status === 'running' && isStaleAgent(agent.lastSeen);

  const statusVariant = agent.status === 'running' ? 'success' : agent.status === 'error' ? 'danger' : 'warning';

  return (
    <div className="p-4 bg-card rounded-lg border border-boundary">
      <div className="flex items-start justify-between">
        <div className="space-y-1">
          <h3 className="font-medium text-gray-900 dark:text-gray-100">
            {agent.agentName}
          </h3>
          <Badge variant={statusVariant}>{agent.status.toUpperCase()}</Badge>
        </div>

        {isStale && <StaleWarning />}
      </div>

      <div className="mt-4 space-y-2 text-sm">
        <div className="flex justify-between">
          <span className="text-muted">Last seen</span>
          <span className="text-gray-700 dark:text-gray-300 tabular-nums">
            {formatRelativeTime(agent.lastSeen)}
          </span>
        </div>

        <div className="flex justify-between">
          <span className="text-muted">Uptime</span>
          <span className="text-gray-700 dark:text-gray-300 tabular-nums">
            {formatUptime(agent.uptimeSeconds)}
          </span>
        </div>
      </div>

      {onViewLogs && (
        <button
          onClick={onViewLogs}
          className="mt-4 w-full py-2 text-sm text-blue-600 dark:text-blue-400 hover:bg-blue-50 dark:hover:bg-blue-900/20 rounded-md transition-all duration-normal ease-out-expo"
        >
          View Logs
        </button>
      )}
    </div>
  );
}

/**
 * Check if agent is stale (last seen > 60 seconds ago)
 */
function isStaleAgent(lastSeen: string): boolean {
  const lastSeenTime = new Date(lastSeen).getTime();
  const now = Date.now();
  const diffSeconds = (now - lastSeenTime) / 1000;
  return diffSeconds > 60;
}

/**
 * Format uptime in human-readable format
 */
function formatUptime(seconds: number): string {
  if (seconds < 60) {
    return `${Math.floor(seconds)}s`;
  }
  if (seconds < 3600) {
    return `${Math.floor(seconds / 60)}m`;
  }
  if (seconds < 86400) {
    const hours = Math.floor(seconds / 3600);
    const minutes = Math.floor((seconds % 3600) / 60);
    return `${hours}h ${minutes}m`;
  }
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  return `${days}d ${hours}h`;
}