'use client';

import { Sidebar } from '@/components/layout/Sidebar';
import { Header } from '@/components/layout/Header';
import { BrokerStatusPanel } from '@/components/broker/BrokerStatusPanel';
import { BrokerOrdersTable } from '@/components/broker/BrokerOrdersTable';
import { useBrokerStatus } from '@/hooks/useBrokerStatus';

export default function BrokerPage() {
  const { health, positions, isLoading, error, lastUpdated, refetch } =
    useBrokerStatus(15000);

  return (
    <div className="flex min-h-screen">
      <Sidebar />
      <div className="flex-1 pl-64">
        <Header />
        <main className="p-6">
          <div className="space-y-6">
            {/* Page Header */}
            <div className="flex items-center justify-between">
              <div>
                <h1 className="text-2xl font-bold text-gray-900 dark:text-gray-100">
                  Broker Execution
                </h1>
                <p className="text-sm text-gray-500 dark:text-gray-400 mt-0.5">
                  IBKR Gateway status and live position monitoring — refreshes every 15 s
                </p>
              </div>
              <button
                onClick={refetch}
                className="inline-flex items-center gap-2 px-3 py-1.5 text-sm text-gray-600 dark:text-gray-300 bg-white dark:bg-gray-800 border border-gray-200 dark:border-gray-700 rounded-lg hover:bg-gray-50 dark:hover:bg-gray-700 transition-colors"
              >
                <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2}
                    d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
                </svg>
                Refresh
              </button>
            </div>

            {/* Status Cards */}
            <BrokerStatusPanel
              health={health}
              isLoading={isLoading}
              error={error}
              lastUpdated={lastUpdated}
            />

            {/* Positions Table */}
            <BrokerOrdersTable positions={positions} isLoading={isLoading} />
          </div>
        </main>
      </div>
    </div>
  );
}
