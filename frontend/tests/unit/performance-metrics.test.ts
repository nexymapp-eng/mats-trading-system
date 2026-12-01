import { describe, it, expect } from 'vitest';
import { mapPortfolio } from '@/lib/dashboard/adapter';
import type { Portfolio } from '@/types';

describe('Performance Metrics & Financial Calculations (Session 10)', () => {
  describe('Sharpe Ratio & Max Drawdown calculations', () => {
    it('calculates 0% max drawdown when all trades are winning', () => {
      // Simulating the chronological equity peak curve logic
      const trades = [
        { closedAt: '2026-08-01T10:00:00Z', pnlPct: 5.0 },
        { closedAt: '2026-08-02T10:00:00Z', pnlPct: 3.0 },
        { closedAt: '2026-08-03T10:00:00Z', pnlPct: 8.0 },
      ];

      let runningPeak = 0;
      let cumulativeReturn = 0;
      let maxDrawdown = 0;

      for (const trade of trades) {
        cumulativeReturn += trade.pnlPct;
        if (cumulativeReturn > runningPeak) {
          runningPeak = cumulativeReturn;
        }
        const currentDrawdown = runningPeak - cumulativeReturn;
        if (currentDrawdown > maxDrawdown) {
          maxDrawdown = currentDrawdown;
        }
      }

      expect(maxDrawdown).toBe(0);
      expect(runningPeak).toBe(16.0);
    });

    it('accurately calculates max drawdown during a losing drawdown period', () => {
      const trades = [
        { closedAt: '2026-08-01T10:00:00Z', pnlPct: 10.0 }, // peak = 10, cum = 10
        { closedAt: '2026-08-02T10:00:00Z', pnlPct: -4.0 }, // peak = 10, cum = 6, dd = 4
        { closedAt: '2026-08-03T10:00:00Z', pnlPct: -3.0 }, // peak = 10, cum = 3, dd = 7
        { closedAt: '2026-08-04T10:00:00Z', pnlPct: 5.0 },  // peak = 10, cum = 8, dd = 2
      ];

      let runningPeak = 0;
      let cumulativeReturn = 0;
      let maxDrawdown = 0;

      for (const trade of trades) {
        cumulativeReturn += trade.pnlPct;
        if (cumulativeReturn > runningPeak) {
          runningPeak = cumulativeReturn;
        }
        const currentDrawdown = runningPeak - cumulativeReturn;
        if (currentDrawdown > maxDrawdown) {
          maxDrawdown = currentDrawdown;
        }
      }

      expect(maxDrawdown).toBe(7.0);
    });

    it('calculates Sharpe Ratio from percentage returns rather than raw dollar amounts', () => {
      const percentageReturns = [2.0, 4.0, -1.0, 3.0];
      const avgReturn = percentageReturns.reduce((a, b) => a + b, 0) / percentageReturns.length; // 2.0
      const variance =
        percentageReturns.reduce((sum, r) => sum + Math.pow(r - avgReturn, 2), 0) /
        (percentageReturns.length - 1);
      const stdDev = Math.sqrt(variance);
      const sharpe = stdDev > 0 ? avgReturn / stdDev : 0;

      expect(avgReturn).toBe(2.0);
      expect(sharpe).toBeGreaterThan(0.5);
    });
  });

  describe('Portfolio Data Mapping (P3-8)', () => {
    it('uses portfolio.initialCapital when available', () => {
      const mockPortfolio: Portfolio = {
        id: 'port-1',
        balance: 5500,
        initialCapital: 5000,
        dailyPnl: 100,
        totalPnl: 500,
        isTradingHalted: false,
        haltReason: null,
        isTradingPaused: false,
        pauseReason: null,
        updatedAt: '2026-08-28T00:00:00Z',
      };

      const mapped = mapPortfolio(mockPortfolio, null);
      expect(mapped.initial).toBe(5000);
      expect(mapped.totalPnlPct).toBe(10); // 500 / 5000 * 100 = 10%
    });

    it('falls back gracefully to INITIAL_CAPITAL when portfolio is null', () => {
      const mapped = mapPortfolio(null, null);
      expect(mapped.initial).toBe(1000);
      expect(mapped.totalPnlPct).toBe(0);
    });
  });
});
