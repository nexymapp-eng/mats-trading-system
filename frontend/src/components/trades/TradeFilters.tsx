'use client';

import type { TradeFilters as TradeFiltersType } from '@/types';

interface TradeFiltersProps {
  filters: TradeFiltersType;
  onFilterChange: (filters: TradeFiltersType) => void;
}

export function TradeFilters({ filters, onFilterChange }: TradeFiltersProps) {
  const handleSymbolChange = (symbol: string) => {
    onFilterChange({
      ...filters,
      symbol: symbol || null,
    });
  };

  const handleOutcomeChange = (outcome: string) => {
    onFilterChange({
      ...filters,
      outcome: outcome === 'all' ? null : (outcome as 'win' | 'loss'),
    });
  };

  const handleStartDateChange = (date: string) => {
    onFilterChange({
      ...filters,
      dateRange: {
        ...filters.dateRange,
        start: date ? new Date(date) : null,
      },
    });
  };

  const handleEndDateChange = (date: string) => {
    onFilterChange({
      ...filters,
      dateRange: {
        ...filters.dateRange,
        end: date ? new Date(date) : null,
      },
    });
  };

  const handleClearFilters = () => {
    onFilterChange({
      dateRange: { start: null, end: null },
      symbol: null,
      outcome: null,
    });
  };

  const hasActiveFilters =
    filters.symbol ||
    filters.outcome ||
    filters.dateRange.start ||
    filters.dateRange.end;

  return (
    <div className="flex flex-wrap items-center gap-4 p-4 bg-card rounded-lg border border-boundary">
      {/* Symbol Filter */}
      <div className="flex items-center gap-2">
        <label htmlFor="symbol-filter" className="text-sm font-medium text-gray-700 dark:text-gray-300">
          Symbol
        </label>
        <input
          id="symbol-filter"
          type="text"
          placeholder="e.g., BTCUSDT"
          value={filters.symbol || ''}
          onChange={(e) => handleSymbolChange(e.target.value)}
          className="px-3 py-1.5 text-sm border border-boundary rounded-md bg-surface text-foreground focus:outline-none focus:ring-2 focus:ring-primary/50 transition-all duration-fast"
        />
      </div>

      {/* Outcome Filter */}
      <div className="flex items-center gap-2">
        <label htmlFor="outcome-filter" className="text-sm font-medium text-gray-700 dark:text-gray-300">
          Outcome
        </label>
        <select
          id="outcome-filter"
          value={filters.outcome || 'all'}
          onChange={(e) => handleOutcomeChange(e.target.value)}
          className="px-3 py-1.5 text-sm border border-boundary rounded-md bg-surface text-foreground focus:outline-none focus:ring-2 focus:ring-primary/50 transition-all duration-fast"
        >
          <option value="all">All</option>
          <option value="win">Win</option>
          <option value="loss">Loss</option>
        </select>
      </div>

      {/* Date Range Filters */}
      <div className="flex items-center gap-2">
        <label className="text-sm font-medium text-gray-700 dark:text-gray-300">
          From
        </label>
        <input
          type="date"
          value={filters.dateRange.start?.toISOString().split('T')[0] || ''}
          onChange={(e) => handleStartDateChange(e.target.value)}
          className="px-3 py-1.5 text-sm border border-boundary rounded-md bg-surface text-foreground focus:outline-none focus:ring-2 focus:ring-primary/50 transition-all duration-fast"
        />
      </div>

      <div className="flex items-center gap-2">
        <label className="text-sm font-medium text-gray-700 dark:text-gray-300">
          To
        </label>
        <input
          type="date"
          value={filters.dateRange.end?.toISOString().split('T')[0] || ''}
          onChange={(e) => handleEndDateChange(e.target.value)}
          className="px-3 py-1.5 text-sm border border-boundary rounded-md bg-surface text-foreground focus:outline-none focus:ring-2 focus:ring-primary/50 transition-all duration-fast"
        />
      </div>

      {/* Clear Filters Button */}
      {hasActiveFilters && (
        <button
          onClick={handleClearFilters}
          className="ml-auto px-3 py-1.5 text-sm text-muted hover:text-foreground transition-all duration-normal ease-out-expo"
        >
          Clear filters
        </button>
      )}
    </div>
  );
}