'use client';

import { Badge } from '@/components/ui/Badge';
import type { AlertWithCategory } from '@/types';

interface SeverityBadgeProps {
  severity: AlertWithCategory['severity'];
}

const variantMap: Record<string, 'danger' | 'warning' | 'info'> = {
  critical: 'danger',
  error: 'danger',
  warning: 'warning',
  info: 'info',
};

export function SeverityBadge({ severity }: SeverityBadgeProps) {
  return (
    <Badge variant={variantMap[severity] || 'info'} size="sm">
      {severity.toUpperCase()}
    </Badge>
  );
}