'use client';

import type { BrokerHealth } from '@/hooks/useBrokerStatus';

interface BrokerStatusPanelProps {
  health: BrokerHealth | null;
  isLoading: boolean;
  error: string | null;
  lastUpdated: Date | null;
}

function StatusDot({ on, label }: { on: boolean | null; label: string }) {
  const color =
    on === null ? 'bg-gray-400' : on ? 'bg-emerald-400' : 'bg-red-500';
  const pulse = on ? 'animate-pulse' : '';
  return (
    <div className="flex items-center gap-3">
      <span className={`w-3 h-3 rounded-full ${color} ${pulse} shrink-0`} />
      <span className="text-sm text-gray-700 dark:text-gray-300">{label}</span>
      <span
        className={`ml-auto text-xs font-semibold ${
          on === null
            ? 'text-gray-400'
            : on
            ? 'text-emerald-600 dark:text-emerald-400'
            : 'text-red-600 dark:text-red-400'
        }`}
      >
        {on === null ? '—' : on ? 'OK' : 'FAIL'}
      </span>
    </div>
  );
}

export function BrokerStatusPanel({
  health,
  isLoading,
  error,
  lastUpdated,
}: BrokerStatusPanelProps) {
  const liveTradingEnabled = health?.live_trading_enabled ?? false;

  return (
    <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
      {/* IBKR Connection Card */}
      <div className="bg-white dark:bg-gray-800 rounded-xl border border-gray-200 dark:border-gray-700 p-5 shadow-sm">
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-sm font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wide">
            IBKR Gateway
          </h2>
          {isLoading && (
            <span className="text-xs text-gray-400 animate-pulse">Polling…</span>
          )}
          {!isLoading && lastUpdated && (
            <span className="text-xs text-gray-400">
              Updated {lastUpdated.toLocaleTimeString()}
            </span>
          )}
        </div>

        {error ? (
          <div className="flex items-center gap-2 text-red-500 text-sm">
            <span className="w-3 h-3 rounded-full bg-red-500 shrink-0" />
            Broker agent unreachable
          </div>
        ) : (
          <div className="space-y-3">
            <StatusDot
              on={health?.gateway_connected ?? null}
              label="Gateway connected"
            />
            <StatusDot
              on={health?.session_valid ?? null}
              label="Session valid"
            />
          </div>
        )}
      </div>

      {/* Live Trading Status Card */}
      <div
        className={`rounded-xl border p-5 shadow-sm transition-colors ${
          liveTradingEnabled
            ? 'bg-emerald-50 dark:bg-emerald-900/20 border-emerald-300 dark:border-emerald-700'
            : 'bg-gray-50 dark:bg-gray-800 border-gray-200 dark:border-gray-700'
        }`}
      >
        <h2 className="text-sm font-semibold text-gray-500 dark:text-gray-400 uppercase tracking-wide mb-4">
          Live Trading
        </h2>

        <div className="flex items-center gap-4">
          {/* Big status indicator */}
          <div
            className={`w-14 h-14 rounded-full flex items-center justify-center shrink-0 ${
              liveTradingEnabled
                ? 'bg-emerald-500 shadow-lg shadow-emerald-500/40'
                : 'bg-gray-300 dark:bg-gray-600'
            }`}
          >
            {liveTradingEnabled ? (
              <svg
                className="w-7 h-7 text-white"
                fill="none"
                stroke="currentColor"
                viewBox="0 0 24 24"
              >
                <path
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  strokeWidth={2}
                  d="M13 10V3L4 14h7v7l9-11h-7z"
                />
              </svg>
            ) : (
              <svg
                className="w-7 h-7 text-white"
                fill="none"
                stroke="currentColor"
                viewBox="0 0 24 24"
              >
                <path
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  strokeWidth={2}
                  d="M18.364 18.364A9 9 0 005.636 5.636m12.728 12.728A9 9 0 015.636 5.636m12.728 12.728L5.636 5.636"
                />
              </svg>
            )}
          </div>

          <div>
            <p
              className={`text-2xl font-bold ${
                liveTradingEnabled
                  ? 'text-emerald-700 dark:text-emerald-300'
                  : 'text-gray-500 dark:text-gray-400'
              }`}
            >
              {liveTradingEnabled ? 'ENABLED' : 'DISABLED'}
            </p>
            <p className="text-xs text-gray-500 dark:text-gray-400 mt-0.5">
              {liveTradingEnabled
                ? 'Real orders are being sent to IBKR'
                : 'Paper mode — no real orders placed'}
            </p>
          </div>
        </div>

        {!liveTradingEnabled && (
          <p className="mt-4 text-xs text-amber-600 dark:text-amber-400 bg-amber-50 dark:bg-amber-900/20 border border-amber-200 dark:border-amber-800 rounded-lg px-3 py-2">
            ⚠️ Live trading is disabled by the risk killswitch. Check system alerts if unexpected.
          </p>
        )}
      </div>
    </div>
  );
}
