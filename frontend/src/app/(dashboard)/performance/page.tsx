'use client';

import { Sidebar } from '@/components/layout/Sidebar';
import { Header } from '@/components/layout/Header';
import { usePerformanceMetrics } from '@/hooks/usePerformanceMetrics';
import { LoadingSpinner } from '@/components/ui/LoadingSpinner';
import { EmptyState } from '@/components/ui/EmptyState';
import { Card } from '@/components/ui/Card';
import { PnLLineChart } from '@/components/performance/PnLLineChart';
import { WinRatePieChart } from '@/components/performance/WinRatePieChart';
import { SharpeRatioGauge } from '@/components/performance/SharpeRatioGauge';
import { DrawdownAreaChart } from '@/components/performance/DrawdownAreaChart';
import { CalendarHeatmap } from '@/components/performance/CalendarHeatmap';
import { TimeRangeSelector } from '@/components/performance/TimeRangeSelector';
import { formatCurrency, formatPercentage } from '@/lib/utils/format';

export default function PerformancePage() {
  const {
    metrics,
    pnlData,
    drawdownData,
    winLossData,
    selectedTimeRange,
    setSelectedTimeRange,
    isLoading,
    error,
  } = usePerformanceMetrics();

  if (isLoading) {
    return (
      <div className="flex min-h-screen">
        <Sidebar />
        <div className="flex-1 pl-64">
          <Header />
          <main className="flex items-center justify-center p-6">
            <LoadingSpinner size="lg" />
          </main>
        </div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="flex min-h-screen">
        <Sidebar />
        <div className="flex-1 pl-64">
          <Header />
          <main className="p-6">
            <EmptyState
              title="Failed to load performance data"
              description={error.message}
              icon="error"
            />
          </main>
        </div>
      </div>
    );
  }

  return (
    <div className="flex min-h-screen">
      <Sidebar />
      <div className="flex-1 pl-64">
        <Header />
        <main className="p-6">
          <div className="space-y-6">
            {/* Page Header */}
            <div className="flex items-center justify-between">
              <h1 className="text-2xl font-bold text-gray-900 dark:text-gray-100">
                Performance Analytics
              </h1>
              <TimeRangeSelector
                selected={selectedTimeRange}
                onChange={setSelectedTimeRange}
              />
            </div>

            {/* Summary Cards */}
            <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
              <Card className="p-4">
                <p className="text-sm text-gray-500 dark:text-gray-400">Total P&L</p>
                <p
                  className={`text-2xl font-bold ${
                    metrics.totalPnl >= 0
                      ? 'text-green-600 dark:text-green-400'
                      : 'text-red-600 dark:text-red-400'
                  }`}
                >
                  {formatCurrency(metrics.totalPnl)}
                </p>
              </Card>
              <Card className="p-4">
                <p className="text-sm text-gray-500 dark:text-gray-400">Win Rate</p>
                <p className="text-2xl font-bold text-gray-900 dark:text-gray-100">
                  {formatPercentage(metrics.winRate)}
                </p>
              </Card>
              <Card className="p-4">
                <p className="text-sm text-gray-500 dark:text-gray-400">Total Trades</p>
                <p className="text-2xl font-bold text-gray-900 dark:text-gray-100">
                  {metrics.totalTrades}
                </p>
              </Card>
              <Card className="p-4">
                <p className="text-sm text-gray-500 dark:text-gray-400">Max Drawdown</p>
                <p className="text-2xl font-bold text-red-600 dark:text-red-400">
                  {formatPercentage(metrics.maxDrawdown)}
                </p>
              </Card>
            </div>

            {/* Charts Row 1 */}
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
              <Card>
                <div className="p-4 border-b border-gray-200 dark:border-gray-700">
                  <h2 className="font-medium text-gray-900 dark:text-gray-100">
                    Cumulative P&L
                  </h2>
                </div>
                <div className="p-4">
                  <PnLLineChart data={pnlData} />
                </div>
              </Card>

              <Card>
                <div className="p-4 border-b border-gray-200 dark:border-gray-700">
                  <h2 className="font-medium text-gray-900 dark:text-gray-100">
                    Win/Loss Ratio
                  </h2>
                </div>
                <div className="p-4">
                  <WinRatePieChart data={winLossData} />
                </div>
              </Card>
            </div>

            {/* Charts Row 2 */}
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
              <Card>
                <div className="p-4 border-b border-gray-200 dark:border-gray-700">
                  <h2 className="font-medium text-gray-900 dark:text-gray-100">
                    Sharpe Ratio
                  </h2>
                </div>
                <div className="p-4 flex items-center justify-center">
                  <SharpeRatioGauge value={metrics.sharpeRatio} />
                </div>
              </Card>

              <Card>
                <div className="p-4 border-b border-gray-200 dark:border-gray-700">
                  <h2 className="font-medium text-gray-900 dark:text-gray-100">
                    Drawdown
                  </h2>
                </div>
                <div className="p-4">
                  <DrawdownAreaChart data={drawdownData} />
                </div>
              </Card>
            </div>

            {/* Calendar Heatmap */}
            <CalendarHeatmap />
          </div>
        </main>
      </div>
    </div>
  );
}