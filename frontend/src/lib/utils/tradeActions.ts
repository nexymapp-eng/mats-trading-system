export async function closeTrade(tradeId: string): Promise<unknown> {
  const response = await fetch(
    `/api/mats/trades/${tradeId}/close`,
    {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        exit_price: null,
        close_reason: 'manual_close',
        is_manual: true,
        operator_rationale: 'Closed by user via dashboard'
      })
    }
  );

  if (!response.ok) {
    const err = await response.json();
    let message = 'Failed to close trade';
    if (err.error?.message) {
      message = err.error.message;
    } else if (typeof err.detail === 'string') {
      message = err.detail;
    } else if (Array.isArray(err.detail)) {
      message = err.detail.map((d: { msg?: string }) => d.msg || JSON.stringify(d)).join('; ');
    }
    throw new Error(message);
  }

  return response.json();
}

export async function modifyTrade(
  tradeId: string,
  stopLoss: string | null | undefined,
  takeProfit: string | null | undefined,
  rationale: string,
  expectedVersion: number | null | undefined
): Promise<unknown> {
  const body: {
    operator_rationale: string
    expected_version: number | null | undefined
    stop_loss?: number
    take_profit?: number
  } = {
    operator_rationale: rationale,
    expected_version: expectedVersion,
  };
  if (stopLoss && stopLoss.trim()) {
    const parsed = Number(stopLoss.trim());
    if (Number.isFinite(parsed) && parsed > 0) {
      body.stop_loss = parsed;
    }
  }
  if (takeProfit && takeProfit.trim()) {
    const parsed = Number(takeProfit.trim());
    if (Number.isFinite(parsed) && parsed > 0) {
      body.take_profit = parsed;
    }
  }

  const response = await fetch(
    `/api/mats/trades/${tradeId}/modify`,
    {
      method: 'PATCH',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(body)
    }
  );

  if (!response.ok) {
    const err = await response.json();
    let message = 'Failed to modify trade';
    if (err.error?.message) {
      message = err.error.message;
    } else if (typeof err.detail === 'string') {
      message = err.detail;
    } else if (Array.isArray(err.detail)) {
      message = err.detail.map((d: { msg?: string }) => d.msg || JSON.stringify(d)).join('; ');
    }
    throw new Error(message);
  }

  return response.json();
}
