import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AlertItem } from '../../../src/components/alerts/AlertItem';
import type { AlertWithCategory } from '../../../src/types';

const mockAlert: AlertWithCategory = {
  id: '1',
  severity: 'warning',
  category: 'system',
  title: 'System Warning',
  message: 'Test warning message',
  read: false,
  createdAt: '2024-01-15T10:00:00Z',
};

describe('AlertItem', () => {
  it('renders alert message', () => {
    render(<AlertItem alert={mockAlert} />);
    expect(screen.getByText('Test warning message')).toBeDefined();
  });

  it('renders severity badge', () => {
    render(<AlertItem alert={mockAlert} />);
    expect(screen.getByText('WARNING')).toBeDefined();
  });

  it('shows CRITICAL badge for critical alerts', () => {
    const critical: AlertWithCategory = { ...mockAlert, severity: 'critical' };
    render(<AlertItem alert={critical} />);
    expect(screen.getByText('CRITICAL')).toBeDefined();
  });

  it('shows INFO badge for info alerts', () => {
    const info: AlertWithCategory = { ...mockAlert, severity: 'info' };
    render(<AlertItem alert={info} />);
    expect(screen.getByText('INFO')).toBeDefined();
  });

  it('shows ERROR badge for error alerts', () => {
    const errorAlert: AlertWithCategory = { ...mockAlert, severity: 'error' };
    render(<AlertItem alert={errorAlert} />);
    expect(screen.getByText('ERROR')).toBeDefined();
  });

  it('shows mark as read button for unread alerts', () => {
    render(<AlertItem alert={mockAlert} onMarkAsRead={vi.fn()} />);
    expect(screen.getByLabelText('Mark as read')).toBeDefined();
  });

  it('hides mark as read button for read alerts', () => {
    const readAlert = { ...mockAlert, read: true };
    render(<AlertItem alert={readAlert} />);
    expect(screen.queryByLabelText('Mark as read')).toBeNull();
  });
});
