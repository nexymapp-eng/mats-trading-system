'use client';

import { useState } from 'react';
import { Sidebar } from '@/components/layout/Sidebar';
import { Header } from '@/components/layout/Header';
import { AlertList } from '@/components/alerts/AlertList';
import { useAlerts } from '@/hooks/useAlerts';
import { LoadingSpinner } from '@/components/ui/LoadingSpinner';
import { EmptyState } from '@/components/ui/EmptyState';
import { Badge } from '@/components/ui/Badge';
import type { AlertCategory, AlertSeverity } from '@/hooks/useAlerts';

export default function AlertsPage() {
  const {
    alerts,
    isLoading,
    error,
    markAsRead,
    markAllAsRead,
    unreadCount,
    categoryFilter,
    setCategoryFilter,
    severityFilter,
    setSeverityFilter,
    tradeFilterLogs,
  } = useAlerts();

  const [activeTab, setActiveTab] = useState<'all' | 'trade_filters'>('all');

  const categories: { value: AlertCategory; label: string }[] = [
    { value: 'all', label: 'All' },
    { value: 'trade', label: 'Trade' },
    { value: 'agent_down', label: 'Agent Health' },
    { value: 'circuit_breaker', label: 'Capital' },
    { value: 'system', label: 'System' },
  ];

  const severities: { value: AlertSeverity; label: string }[] = [
    { value: 'all', label: 'All' },
    { value: 'critical', label: 'Critical' },
    { value: 'error', label: 'Error' },
    { value: 'warning', label: 'Warning' },
    { value: 'info', label: 'Info' },
  ];

  const displayAlerts = activeTab === 'trade_filters' ? tradeFilterLogs : alerts;

  return (
    <div className="flex min-h-screen">
      <Sidebar />
      <div className="flex-1 pl-64">
        <Header />
        <main className="p-6">
          <div className="space-y-6">
            {/* Page Header */}
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-3">
                <h1 className="text-2xl font-bold text-gray-900 dark:text-gray-100">
                  Alerts
                </h1>
                {unreadCount > 0 && (
                  <Badge variant="danger">{unreadCount} unread</Badge>
                )}
              </div>
              {unreadCount > 0 && (
                <button
                  onClick={markAllAsRead}
                  className="px-4 py-2 text-sm font-medium text-blue-600 dark:text-blue-400 hover:bg-blue-50 dark:hover:bg-blue-900/20 rounded-lg transition-colors"
                >
                  Mark all as read
                </button>
              )}
            </div>

            {/* Tabs */}
            <div className="flex items-center gap-2 border-b border-gray-200 dark:border-gray-700">
              <button
                onClick={() => setActiveTab('all')}
                className={`px-4 py-2 text-sm font-medium border-b-2 transition-colors ${
                  activeTab === 'all'
                    ? 'border-blue-500 text-blue-600 dark:text-blue-400'
                    : 'border-transparent text-gray-500 dark:text-gray-400 hover:text-gray-700 dark:hover:text-gray-300'
                }`}
              >
                All Alerts
              </button>
              <button
                onClick={() => setActiveTab('trade_filters')}
                className={`px-4 py-2 text-sm font-medium border-b-2 transition-colors ${
                  activeTab === 'trade_filters'
                    ? 'border-blue-500 text-blue-600 dark:text-blue-400'
                    : 'border-transparent text-gray-500 dark:text-gray-400 hover:text-gray-700 dark:hover:text-gray-300'
                }`}
              >
                Trade Filters
                {tradeFilterLogs.length > 0 && (
                  <span className="ml-1.5 px-1.5 py-0.5 text-xs bg-yellow-100 dark:bg-yellow-900 text-yellow-800 dark:text-yellow-200 rounded-full">
                    {tradeFilterLogs.length}
                  </span>
                )}
              </button>
            </div>

            {/* Filters */}
            {activeTab === 'all' && (
              <div className="flex flex-wrap items-center gap-3">
                <div className="flex items-center gap-2">
                  <span className="text-sm text-gray-500 dark:text-gray-400">Category:</span>
                  <div className="flex gap-1">
                    {categories.map((cat) => (
                      <button
                        key={cat.value}
                        onClick={() => setCategoryFilter(cat.value)}
                        className={`px-3 py-1 text-xs font-medium rounded-full transition-colors ${
                          categoryFilter === cat.value
                            ? 'bg-blue-100 dark:bg-blue-900 text-blue-700 dark:text-blue-300'
                            : 'bg-gray-100 dark:bg-gray-800 text-gray-600 dark:text-gray-400 hover:bg-gray-200 dark:hover:bg-gray-700'
                        }`}
                      >
                        {cat.label}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <span className="text-sm text-gray-500 dark:text-gray-400">Severity:</span>
                  <div className="flex gap-1">
                    {severities.map((sev) => (
                      <button
                        key={sev.value}
                        onClick={() => setSeverityFilter(sev.value)}
                        className={`px-3 py-1 text-xs font-medium rounded-full transition-colors ${
                          severityFilter === sev.value
                            ? 'bg-blue-100 dark:bg-blue-900 text-blue-700 dark:text-blue-300'
                            : 'bg-gray-100 dark:bg-gray-800 text-gray-600 dark:text-gray-400 hover:bg-gray-200 dark:hover:bg-gray-700'
                        }`}
                      >
                        {sev.label}
                      </button>
                    ))}
                  </div>
                </div>
              </div>
            )}

            {/* Content */}
            {isLoading ? (
              <div className="flex items-center justify-center py-12">
                <LoadingSpinner size="lg" />
              </div>
            ) : error ? (
              <EmptyState
                title="Failed to load alerts"
                description={error.message}
                icon="error"
              />
            ) : displayAlerts.length === 0 ? (
              <EmptyState
                title={activeTab === 'trade_filters' ? 'No trade filter logs' : 'No alerts'}
                description={
                  activeTab === 'trade_filters'
                    ? 'Trade filter logs will appear here when trades are filtered.'
                    : 'System alerts will appear here when triggered.'
                }
                icon="alerts"
              />
            ) : (
              <AlertList alerts={displayAlerts} onMarkAsRead={markAsRead} />
            )}
          </div>
        </main>
      </div>
    </div>
  );
}
