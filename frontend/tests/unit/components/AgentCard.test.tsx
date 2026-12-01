import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AgentCard } from '../../../src/components/agents/AgentCard';
import type { AgentStatus } from '../../../src/types';

const mockAgent: AgentStatus = {
  agentId: 'trading-agent',
  agentName: 'Trading Agent',
  status: 'running',
  lastSeen: new Date().toISOString(),
  uptimeSeconds: 3600,
};

describe('AgentCard', () => {
  it('renders agent name', () => {
    render(<AgentCard agent={mockAgent} />);
    expect(screen.getByText('Trading Agent')).toBeDefined();
  });

  it('renders running status badge', () => {
    render(<AgentCard agent={mockAgent} />);
    expect(screen.getByText('RUNNING')).toBeDefined();
  });

  it('renders uptime', () => {
    render(<AgentCard agent={mockAgent} />);
    expect(screen.getByText('1h 0m')).toBeDefined();
  });

  it('shows view logs button when callback provided', () => {
    render(<AgentCard agent={mockAgent} onViewLogs={vi.fn()} />);
    expect(screen.getByText('View Logs')).toBeDefined();
  });

  it('shows stale warning for stale agent', () => {
    const staleAgent = {
      ...mockAgent,
      lastSeen: new Date(Date.now() - 120000).toISOString(), // 2 minutes ago
    };
    render(<AgentCard agent={staleAgent} />);
    expect(screen.getByText('STALE')).toBeDefined();
  });
});