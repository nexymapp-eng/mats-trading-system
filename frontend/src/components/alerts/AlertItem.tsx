'use client';

import type { AlertWithCategory } from '@/types';
import { SeverityBadge } from './SeverityBadge';
import { formatRelativeTime } from '@/lib/utils/format';
import { MarkAsReadButton } from './MarkAsReadButton';
import { Badge } from '@/components/ui/Badge';

interface AlertItemProps {
  alert: AlertWithCategory;
  onMarkAsRead?: (id: string) => void;
}

const categoryLabels: Record<string, string> = {
  agent_down: 'Agent Health',
  circuit_breaker: 'Capital',
  trade: 'Trade',
  system: 'System',
};

const categoryColors: Record<string, 'default' | 'success' | 'warning' | 'danger' | 'info'> = {
  agent_down: 'danger',
  circuit_breaker: 'warning',
  trade: 'info',
  system: 'default',
};

export function AlertItem({ alert, onMarkAsRead }: AlertItemProps) {
  return (
    <div
      className={`p-4 rounded-lg border transition-all duration-normal ease-out-expo ${
        alert.read
          ? 'bg-white dark:bg-gray-800 border-gray-200 dark:border-gray-700'
          : 'bg-blue-50 dark:bg-blue-900/20 border-blue-200 dark:border-blue-800'
      }`}
    >
      <div className="flex items-start gap-3">
        <SeverityBadge severity={alert.severity} />
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2 mb-1">
            <Badge variant={categoryColors[alert.category] || 'default'} size="sm">
              {categoryLabels[alert.category] || alert.category}
            </Badge>
            <span className="text-xs font-medium text-gray-700 dark:text-gray-300">
              {alert.title}
            </span>
          </div>
          <p className="text-sm text-gray-900 dark:text-gray-100">
            {alert.message}
          </p>
          <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
            {formatRelativeTime(alert.createdAt)}
          </p>
        </div>
        {!alert.read && onMarkAsRead && (
          <MarkAsReadButton onClick={() => onMarkAsRead(alert.id)} />
        )}
      </div>
    </div>
  );
}