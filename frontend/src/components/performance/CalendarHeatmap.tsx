'use client';

import { useDailyPnL } from '@/hooks/useDailyPnL';
import { Card } from '@/components/ui/Card';
import { formatCurrency } from '@/lib/utils/format';

export function CalendarHeatmap() {
  const { dailyData, isLoading } = useDailyPnL();

  if (isLoading) {
    return (
      <div className="flex items-center justify-center py-12">
        <div className="animate-pulse text-gray-400 dark:text-gray-500">Loading calendar...</div>
      </div>
    );
  }

  if (dailyData.length === 0) {
    return (
      <div className="text-center py-8 text-gray-500 dark:text-gray-400 text-sm">
        No closed trades yet. Trading activity will appear here.
      </div>
    );
  }

  // Generate last 12 weeks of days
  const today = new Date();
  const days: { date: string; pnl: number | null; tradeCount: number }[] = [];

  for (let i = 83; i >= 0; i--) {
    const d = new Date(today);
    d.setDate(d.getDate() - i);
    const dateStr = d.toISOString().split('T')[0];
    const found = dailyData.find((dd) => dd.date === dateStr);
    days.push({
      date: dateStr,
      pnl: found ? found.pnl : null,
      tradeCount: found ? found.tradeCount : 0,
    });
  }

  // Group into weeks (columns in our grid)
  const weeks: typeof days[] = [];
  for (let i = 0; i < days.length; i += 7) {
    weeks.push(days.slice(i, i + 7));
  }

  const getColor = (pnl: number | null) => {
    if (pnl === null) return 'bg-gray-100 dark:bg-gray-800';
    if (pnl > 0) {
      const intensity = Math.min(Math.abs(pnl) / 500, 1);
      if (intensity > 0.7) return 'bg-green-600 dark:bg-green-500';
      if (intensity > 0.4) return 'bg-green-500 dark:bg-green-400';
      if (intensity > 0.2) return 'bg-green-400 dark:bg-green-300';
      return 'bg-green-300 dark:bg-green-200';
    }
    const intensity = Math.min(Math.abs(pnl) / 500, 1);
    if (intensity > 0.7) return 'bg-red-600 dark:bg-red-500';
    if (intensity > 0.4) return 'bg-red-500 dark:bg-red-400';
    if (intensity > 0.2) return 'bg-red-400 dark:bg-red-300';
    return 'bg-red-300 dark:bg-red-200';
  };

  const dayLabels = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];

  return (
    <Card className="p-4">
      <div className="flex items-center justify-between mb-4">
        <h3 className="font-semibold text-gray-900 dark:text-gray-100">Trading Calendar</h3>
        <div className="flex items-center gap-2 text-xs">
          <span className="text-gray-500 dark:text-gray-400">Less</span>
          <div className="flex gap-0.5">
            <div className="w-3 h-3 bg-gray-100 dark:bg-gray-800 rounded-sm" />
            <div className="w-3 h-3 bg-green-300 dark:bg-green-200 rounded-sm" />
            <div className="w-3 h-3 bg-green-500 dark:bg-green-400 rounded-sm" />
            <div className="w-3 h-3 bg-green-600 dark:bg-green-500 rounded-sm" />
          </div>
          <span className="text-gray-500 dark:text-gray-400">More</span>
        </div>
      </div>

      <div className="flex gap-1 overflow-x-auto pb-2">
        {/* Day labels */}
        <div className="flex flex-col gap-1 mr-1">
          {dayLabels.map((label) => (
            <div key={label} className="h-3 w-6 text-[8px] text-gray-400 dark:text-gray-500 flex items-center justify-end pr-1">
              {label[0]}
            </div>
          ))}
        </div>

        {/* Weeks */}
        {weeks.map((week, weekIdx) => (
          <div key={weekIdx} className="flex flex-col gap-1">
            {week.map((day, dayIdx) => (
              <div
                key={`${weekIdx}-${dayIdx}`}
                className={`w-3 h-3 rounded-sm ${getColor(day.pnl)} cursor-pointer hover:ring-2 hover:ring-blue-400 transition-all`}
                title={`${day.date}: ${day.pnl !== null ? formatCurrency(day.pnl) : 'No trades'} (${day.tradeCount} trades)`}
              />
            ))}
          </div>
        ))}
      </div>
    </Card>
  );
}
