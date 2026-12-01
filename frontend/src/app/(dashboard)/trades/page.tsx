'use client';

import { useState, useMemo } from 'react';
import { Sidebar } from '@/components/layout/Sidebar';
import { Header } from '@/components/layout/Header';
import { TradesTable } from '@/components/trades/TradesTable';
import { TradeFilters } from '@/components/trades/TradeFilters';
import { TradeDetailModal } from '@/components/trades/TradeDetailModal';
import { TradeModifyModal } from '@/components/trades/TradeModifyModal';
import { useRealtimeTrades } from '@/hooks/useRealtimeTrades';
import { LoadingSpinner } from '@/components/ui/LoadingSpinner';
import { EmptyState } from '@/components/ui/EmptyState';
import { filterTrades, createDefaultFilters } from '@/lib/utils/tradeFilters';
import { closeTrade, modifyTrade } from '@/lib/utils/tradeActions';
import type { Trade, TradeFilters as TradeFiltersType } from '@/types';

export default function TradesPage() {
  const { trades, isLoading, error } = useRealtimeTrades();
  const [filters, setFilters] = useState<TradeFiltersType>(createDefaultFilters());
  const [selectedTrade, setSelectedTrade] = useState<Trade | null>(null);
  const [modifyingTrade, setModifyingTrade] = useState<Trade | null>(null);

  const filteredTrades = useMemo(() => {
    return filterTrades(trades, filters);
  }, [trades, filters]);

  const handleTradeClick = (trade: Trade) => {
    setSelectedTrade(trade);
  };

  const handleCloseModal = () => {
    setSelectedTrade(null);
  };

  const handleCloseTrade = async (tradeId: string) => {
    await closeTrade(tradeId);
    setSelectedTrade(null);
  };

  const handleOpenModifyModal = (trade: Trade) => {
    setSelectedTrade(null);
    setModifyingTrade(trade);
  };

  const handleCloseModifyModal = () => {
    setModifyingTrade(null);
  };

  const handleModifyTrade = async (
    tradeId: string,
    stopLoss: string,
    takeProfit: string,
    rationale: string,
    expectedVersion: number | null | undefined
  ) => {
    await modifyTrade(tradeId, stopLoss, takeProfit, rationale, expectedVersion);
    setModifyingTrade(null);
  };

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
                Trade History
              </h1>
              <p className="text-sm text-gray-500 dark:text-gray-400">
                {filteredTrades.length} trade{filteredTrades.length !== 1 ? 's' : ''}
              </p>
            </div>

            {/* Filters */}
            <TradeFilters filters={filters} onFilterChange={setFilters} />

            {/* Content */}
            {isLoading ? (
              <div className="flex items-center justify-center py-12">
                <LoadingSpinner size="lg" />
              </div>
            ) : error ? (
              <EmptyState
                title="Failed to load trades"
                description={error.message}
                icon="error"
              />
            ) : filteredTrades.length === 0 ? (
              trades.length === 0 ? (
                <EmptyState
                  title="No trades yet"
                  description="Your trade history will appear here once you complete trades."
                  icon="trades"
                />
              ) : (
                <EmptyState
                  title="No matching trades"
                  description="Try adjusting your filters."
                  icon="search"
                />
              )
            ) : (
              <div className="bg-white dark:bg-gray-800 rounded-xl shadow-sm border border-gray-200 dark:border-gray-700">
                <TradesTable trades={filteredTrades} onTradeClick={handleTradeClick} />
              </div>
            )}
          </div>
        </main>
      </div>

      {/* Trade Detail Modal */}
      <TradeDetailModal 
        trade={selectedTrade} 
        onClose={handleCloseModal} 
        onCloseTrade={handleCloseTrade}
        onOpenModifyModal={handleOpenModifyModal}
      />

      {/* Trade Modify Modal */}
      <TradeModifyModal
        trade={modifyingTrade}
        onClose={handleCloseModifyModal}
        onModify={handleModifyTrade}
      />
    </div>
  );
}
