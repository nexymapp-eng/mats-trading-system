'use client';

import { useState, useMemo } from 'react';
import { Sidebar } from '@/components/layout/Sidebar';
import { Header } from '@/components/layout/Header';
import { useEnhancedWatchlist } from '@/hooks/useEnhancedWatchlist';
import { LoadingSpinner } from '@/components/ui/LoadingSpinner';
import { EmptyState } from '@/components/ui/EmptyState';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { formatRelativeTime } from '@/lib/utils/format';
import type { EnhancedWatchlistItem } from '@/types';

export default function WatchlistPage() {
  const { watchlist, isLoading, error, analyzeAsset } = useEnhancedWatchlist();
  const [analyzingSymbol, setAnalyzingSymbol] = useState<string | null>(null);
  const [sortBy, setSortBy] = useState<'scanned' | 'priority' | 'symbol'>('priority');

  const [isAddModalOpen, setIsAddModalOpen] = useState(false);
  const [addSymbol, setAddSymbol] = useState('');
  const [addAssetType, setAddAssetType] = useState('crypto');
  const [addName, setAddName] = useState('');
  const [isAdding, setIsAdding] = useState(false);

  const [deleteConfirmSymbol, setDeleteConfirmSymbol] = useState<string | null>(null);
  const [isDeleting, setIsDeleting] = useState(false);

  const grouped = useMemo(() => {
    const crypto = watchlist.filter((w) => w.assetType === 'crypto');
    const stocks = watchlist.filter((w) => w.assetType === 'us_stock' || w.assetType === 'gulf_stock' || w.assetType === 'stock');
    return { crypto, stocks };
  }, [watchlist]);

  const sortItems = (items: EnhancedWatchlistItem[]) => {
    const sorted = [...items];
    switch (sortBy) {
      case 'scanned':
        return sorted.sort((a, b) => {
          if (!a.lastScannedAt && !b.lastScannedAt) return 0;
          if (!a.lastScannedAt) return 1;
          if (!b.lastScannedAt) return -1;
          return new Date(b.lastScannedAt).getTime() - new Date(a.lastScannedAt).getTime();
        });
      case 'priority':
        return sorted.sort((a, b) => b.priority - a.priority);
      case 'symbol':
        return sorted.sort((a, b) => a.symbol.localeCompare(b.symbol));
      default:
        return sorted;
    }
  };

  const handleAnalyze = async (symbol: string) => {
    setAnalyzingSymbol(symbol);
    try {
      await analyzeAsset(symbol);
    } catch (err) {
      console.error('Analyze failed:', err);
    } finally {
      setAnalyzingSymbol(null);
    }
  };

  const handleAddAsset = async () => {
    if (!addSymbol) return;
    setIsAdding(true);
    try {
      const response = await fetch('/api/mats/watchlist/add', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          symbol: addSymbol.toUpperCase(),
          asset_type: addAssetType,
          name: addName || undefined
        })
      });
      if (!response.ok) throw new Error('Failed to add asset');
      alert('Asset added successfully!');
      setIsAddModalOpen(false);
      setAddSymbol('');
      setAddName('');
      window.location.reload();
    } catch (err) {
      console.error('Error adding asset:', err);
      alert('Error adding asset');
    } finally {
      setIsAdding(false);
    }
  };

  const handleDeleteAsset = async (symbol: string) => {
    setIsDeleting(true);
    try {
      const encodedSymbol = encodeURIComponent(symbol);
      const response = await fetch(`/api/mats/watchlist/${encodedSymbol}`, {
        method: 'DELETE',
      });
      if (!response.ok) throw new Error('Failed to delete asset');
      setDeleteConfirmSymbol(null);
      window.location.reload();
    } catch (err) {
      console.error('Error removing asset:', err);
      alert('Error removing asset');
    } finally {
      setIsDeleting(false);
    }
  };

  const renderGroup = (title: string, items: EnhancedWatchlistItem[], icon: string) => {
    if (items.length === 0) return null;
    const sorted = sortItems(items);

    return (
      <div className="space-y-3">
        <h2 className="text-lg font-semibold text-gray-800 dark:text-gray-200 flex items-center gap-2">
          <span>{icon}</span> {title}
        </h2>
        <div className="space-y-2">
          {sorted.map((item) => (
            <div
              key={item.id}
              className="p-4 bg-white dark:bg-gray-800 rounded-lg border border-gray-200 dark:border-gray-700 hover:shadow-sm transition-shadow"
            >
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-4 flex-1">
                  <div>
                    <h3 className="font-medium text-gray-900 dark:text-gray-100">
                      {item.symbol}
                    </h3>
                    <p className="text-xs text-gray-500 dark:text-gray-400">{item.name}</p>
                  </div>

                  <Badge
                    variant={
                      item.shariahStatus === 'halal'
                        ? 'success'
                        : item.shariahStatus === 'haram'
                        ? 'danger'
                        : 'warning'
                    }
                    size="sm"
                  >
                    {item.shariahStatus}
                  </Badge>

                  {item.cooldown.isBlocked ? (
                    <Badge variant="danger" size="sm">
                      {item.cooldown.reason === 'existing_open_trade'
                        ? '🔒 Open Trade'
                        : `🔒 Locked ${item.cooldown.remainingText ?? ''}`.trim()}
                    </Badge>
                  ) : (
                    <Badge variant="success" size="sm">
                      ✅ Ready
                    </Badge>
                  )}
                </div>

                <div className="flex items-center gap-4 text-xs">
                  <div className="text-right">
                    <p className="text-gray-500 dark:text-gray-400">Technical</p>
                    <p className="font-medium text-gray-700 dark:text-gray-300">
                      {item.technicalDirection || 'N/A'}{' '}
                      {item.technicalConfidence !== null && `(${item.technicalConfidence}%)`}
                    </p>
                  </div>
                  <div className="text-right">
                    <p className="text-gray-500 dark:text-gray-400">Sentiment</p>
                    <p className="font-medium text-gray-700 dark:text-gray-300">
                      {item.sentiment || 'N/A'}{' '}
                      {item.sentimentConfidence !== null && `(${item.sentimentConfidence}%)`}
                    </p>
                  </div>
                  <div className="text-right min-w-[80px]">
                    <p className="text-gray-500 dark:text-gray-400">Last Scanned</p>
                    <p className="font-medium text-gray-700 dark:text-gray-300">
                      {item.lastScannedAt ? formatRelativeTime(item.lastScannedAt) : 'Never'}
                    </p>
                  </div>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => handleAnalyze(item.symbol)}
                    disabled={analyzingSymbol === item.symbol}
                    className="whitespace-nowrap"
                  >
                    {analyzingSymbol === item.symbol ? '⏳ Analyzing...' : '🔍 Analyze Now'}
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => setDeleteConfirmSymbol(item.symbol)}
                    className="whitespace-nowrap text-red-500 hover:text-red-700 hover:bg-red-50 dark:hover:bg-red-900/20"
                  >
                    🗑️
                  </Button>
                </div>
              </div>
            </div>
          ))}
        </div>
      </div>
    );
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
              <div>
                <h1 className="text-2xl font-bold text-gray-900 dark:text-gray-100">
                  Watchlist
                </h1>
                <p className="text-sm text-gray-500 dark:text-gray-400 mt-1">
                  {watchlist.length} asset{watchlist.length !== 1 ? 's' : ''} monitored
                </p>
              </div>
              <div className="flex items-center gap-4">
                <Button onClick={() => setIsAddModalOpen(true)} className="bg-blue-600 hover:bg-blue-700 text-white">
                  + Add Asset
                </Button>
                <div className="flex items-center gap-2">
                  <span className="text-sm text-gray-500 dark:text-gray-400">Sort by:</span>
                  <select
                  value={sortBy}
                  onChange={(e) => setSortBy(e.target.value as typeof sortBy)}
                  className="text-sm border border-gray-200 dark:border-gray-700 rounded-lg px-3 py-1.5 bg-white dark:bg-gray-800 text-gray-700 dark:text-gray-300"
                >
                  <option value="priority">Priority</option>
                  <option value="scanned">Last Scanned</option>
                  <option value="symbol">Symbol</option>
                </select>
              </div>
            </div>
          </div>

          {/* Content */}
            {isLoading ? (
              <div className="flex items-center justify-center py-12">
                <LoadingSpinner size="lg" />
              </div>
            ) : error ? (
              <EmptyState
                title="Failed to load watchlist"
                description={error.message}
                icon="error"
              />
            ) : watchlist.length === 0 ? (
              <EmptyState
                title="Empty watchlist"
                description="Add assets to track them here."
                icon="watchlist"
              />
            ) : (
              <div className="space-y-6">
                {renderGroup('Crypto', grouped.crypto, '₿')}
                {renderGroup('Stocks', grouped.stocks, '📈')}
              </div>
            )}
          </div>
        </main>
      </div>

      {/* Add Asset Modal */}
      {isAddModalOpen && (
        <div className="fixed inset-0 bg-black/50 backdrop-blur-sm flex items-center justify-center z-50">
          <div className="bg-white dark:bg-gray-800 rounded-lg p-6 w-full max-w-md shadow-2xl">
            <h2 className="text-xl font-bold mb-4 text-gray-900 dark:text-white">Add Asset</h2>
            <div className="space-y-4">
              <div>
                <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">Symbol</label>
                <input
                  type="text"
                  placeholder="e.g. BTCUSDT or AAPL"
                  value={addSymbol}
                  onChange={(e) => setAddSymbol(e.target.value)}
                  className="w-full border border-gray-300 dark:border-gray-600 rounded p-2 bg-white dark:bg-gray-700 text-gray-900 dark:text-white"
                />
              </div>
              <div>
                <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">Asset Type</label>
                <select
                  value={addAssetType}
                  onChange={(e) => setAddAssetType(e.target.value)}
                  className="w-full border border-gray-300 dark:border-gray-600 rounded p-2 bg-white dark:bg-gray-700 text-gray-900 dark:text-white"
                >
                  <option value="crypto">Crypto</option>
                  <option value="us_stock">Stock</option>
                </select>
              </div>
              <div>
                <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">Name (Optional)</label>
                <input
                  type="text"
                  placeholder="e.g. Bitcoin"
                  value={addName}
                  onChange={(e) => setAddName(e.target.value)}
                  className="w-full border border-gray-300 dark:border-gray-600 rounded p-2 bg-white dark:bg-gray-700 text-gray-900 dark:text-white"
                />
              </div>
            </div>
            <div className="mt-6 flex justify-end gap-3">
              <Button variant="ghost" onClick={() => setIsAddModalOpen(false)}>Cancel</Button>
              <Button onClick={handleAddAsset} disabled={isAdding || !addSymbol} className="bg-blue-600 hover:bg-blue-700 text-white">
                {isAdding ? 'Adding...' : 'Confirm'}
              </Button>
            </div>
          </div>
        </div>
      )}

      {/* Delete Confirmation Modal */}
      {deleteConfirmSymbol && (
        <div className="fixed inset-0 bg-black/50 backdrop-blur-sm flex items-center justify-center z-50">
          <div className="bg-white dark:bg-gray-800 rounded-lg p-6 w-full max-w-sm text-center shadow-2xl">
            <h2 className="text-xl font-bold mb-4 text-gray-900 dark:text-white">Confirm Deletion</h2>
            <p className="text-gray-600 dark:text-gray-300 mb-6">
              هل تريد إزالة {deleteConfirmSymbol} من قائمة المراقبة؟
            </p>
            <div className="flex justify-center gap-3">
              <Button variant="ghost" onClick={() => setDeleteConfirmSymbol(null)}>Cancel</Button>
              <Button onClick={() => handleDeleteAsset(deleteConfirmSymbol)} disabled={isDeleting} className="bg-red-600 hover:bg-red-700 text-white">
                {isDeleting ? 'Deleting...' : 'Delete'}
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
