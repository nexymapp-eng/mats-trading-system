'use client';

import type { AlertWithCategory } from '@/types';
import { AlertItem } from './AlertItem';

interface AlertListProps {
  alerts: AlertWithCategory[];
  onMarkAsRead?: (id: string) => void;
}

export function AlertList({ alerts, onMarkAsRead }: AlertListProps) {
  if (alerts.length === 0) {
    return (
      <div className="text-center py-12 text-gray-500 dark:text-gray-400">
        No alerts
      </div>
    );
  }

  return (
    <div className="space-y-3">
      {alerts.map((alert) => (
        <AlertItem key={alert.id} alert={alert} onMarkAsRead={onMarkAsRead} />
      ))}
    </div>
  );
}