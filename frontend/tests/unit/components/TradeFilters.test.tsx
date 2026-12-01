import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { TradeFilters } from '../../../src/components/trades/TradeFilters';
import type { TradeFilters as TradeFiltersType } from '../../../src/types';

const defaultFilters: TradeFiltersType = {
  dateRange: { start: null, end: null },
  symbol: null,
  outcome: null,
};

describe('TradeFilters', () => {
  it('renders all filter inputs', () => {
    render(
      <TradeFilters
        filters={defaultFilters}
        onFilterChange={vi.fn()}
      />
    );
    expect(screen.getByLabelText('Symbol')).toBeDefined();
    expect(screen.getByLabelText('Outcome')).toBeDefined();
  });

  it('calls onFilterChange when symbol changes', () => {
    const onChange = vi.fn();
    render(
      <TradeFilters
        filters={defaultFilters}
        onFilterChange={onChange}
      />
    );
    
    const symbolInput = screen.getByLabelText('Symbol');
    fireEvent.change(symbolInput, { target: { value: 'BTC' } });
    
    expect(onChange).toHaveBeenCalledWith(
      expect.objectContaining({ symbol: 'BTC' })
    );
  });

  it('calls onFilterChange when outcome changes', () => {
    const onChange = vi.fn();
    render(
      <TradeFilters
        filters={defaultFilters}
        onFilterChange={onChange}
      />
    );
    
    const outcomeSelect = screen.getByLabelText('Outcome');
    fireEvent.change(outcomeSelect, { target: { value: 'win' } });
    
    expect(onChange).toHaveBeenCalledWith(
      expect.objectContaining({ outcome: 'win' })
    );
  });

  it('shows clear filters button when filters active', () => {
    const activeFilters: TradeFiltersType = {
      dateRange: { start: new Date(), end: new Date() },
      symbol: 'BTC',
      outcome: 'win',
    };
    
    render(
      <TradeFilters
        filters={activeFilters}
        onFilterChange={vi.fn()}
      />
    );
    
    expect(screen.getByText('Clear filters')).toBeDefined();
  });
});