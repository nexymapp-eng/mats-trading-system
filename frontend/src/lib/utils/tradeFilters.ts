import type { Trade, TradeFilters as TradeFiltersType } from '@/types';

/**
 * Filter trades based on the provided filter criteria
 */
export function filterTrades(trades: Trade[], filters: TradeFiltersType): Trade[] {
  return trades.filter((trade) => {
    // Symbol filter (case-insensitive partial match)
    if (filters.symbol) {
      const symbolLower = filters.symbol.toLowerCase();
      if (!trade.symbol?.toLowerCase().includes(symbolLower)) {
        return false;
      }
    }

    // Outcome filter
    if (filters.outcome && trade.outcome !== filters.outcome) {
      return false;
    }

    // Date range filter
    if (filters.dateRange.start) {
      const tradeDate = trade.closedAt ? new Date(trade.closedAt) : new Date();
      if (tradeDate < filters.dateRange.start) {
        return false;
      }
    }

    if (filters.dateRange.end) {
      const tradeDate = trade.closedAt ? new Date(trade.closedAt) : new Date();
      // Include the end date by setting time to end of day
      const endOfDay = new Date(filters.dateRange.end);
      endOfDay.setHours(23, 59, 59, 999);
      if (tradeDate > endOfDay) {
        return false;
      }
    }

    return true;
  });
}

/**
 * Create default empty filters
 */
export function createDefaultFilters(): TradeFiltersType {
  return {
    dateRange: {
      start: null,
      end: null,
    },
    symbol: null,
    outcome: null,
  };
}