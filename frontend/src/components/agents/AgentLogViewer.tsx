'use client';

import type { AgentLog } from '@/types';
import { formatDateTime } from '@/lib/utils/format';
import { Badge } from '@/components/ui/Badge';

interface AgentLogViewerProps {
  logs: AgentLog[];
  agentName?: string;
  onClose?: () => void;
}

export function AgentLogViewer({ logs, agentName, onClose }: AgentLogViewerProps) {
  const levelVariant = (level: AgentLog['level']) => {
    switch (level) {
      case 'error':
        return 'danger';
      case 'warn':
        return 'warning';
      case 'info':
        return 'info';
      default:
        return 'default';
    }
  };

  return (
    <div className="bg-card rounded-xl shadow-modal border border-boundary overflow-hidden">
      {/* Header */}
      <div className="flex items-center justify-between px-4 py-3 bg-surface border-b border-boundary">
        <h3 className="font-medium text-gray-900 dark:text-gray-100">
          {agentName ? `${agentName} Logs` : 'Agent Logs'}
          <span className="ml-2 text-sm text-muted">
            ({logs.length} entries)
          </span>
        </h3>
        {onClose && (
          <button
            onClick={onClose}
            className="p-1 text-muted hover:text-foreground transition-all duration-normal ease-out-expo"
            aria-label="Close"
          >
            <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        )}
      </div>

      {/* Logs List */}
      <div className="max-h-96 overflow-y-auto">
        {logs.length === 0 ? (
          <div className="p-8 text-center text-muted">
            No logs available
          </div>
        ) : (
          <ul className="divide-y divide-boundary">
            {logs.map((log) => (
              <li
                key={log.id}
                className="px-4 py-3 hover:bg-gray-50 dark:hover:bg-gray-900/50 transition-all duration-normal ease-out-expo"
              >
                <div className="flex items-start gap-3">
                  <Badge variant={levelVariant(log.level)}>
                    {log.level.toUpperCase()}
                  </Badge>
                  <div className="flex-1 min-w-0">
                    <p className="text-sm text-gray-900 dark:text-gray-100 break-words">
                      {log.message}
                    </p>
                    <p className="mt-1 text-xs text-gray-500 dark:text-gray-400 tabular-nums">
                      {formatDateTime(log.timestamp)}
                    </p>
                  </div>
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}