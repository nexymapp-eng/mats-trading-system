'use client';

interface SharpeRatioGaugeProps {
  value: number;
}

export function SharpeRatioGauge({ value }: SharpeRatioGaugeProps) {
  // Normalize sharpe ratio to 0-100 scale
  // Sharpe > 1 is good, > 2 is excellent, < 0 is bad
  const normalizedValue = Math.min(100, Math.max(0, (value + 1) * 40));
  const rotation = (normalizedValue / 100) * 180 - 90;

  // Determine color based on sharpe ratio
  const getColor = (sharpe: number): string => {
    if (sharpe >= 2) return '#22c55e'; // green - excellent
    if (sharpe >= 1) return '#3b82f6'; // blue - good
    if (sharpe >= 0) return '#f59e0b'; // yellow - okay
    return '#ef4444'; // red - bad
  };

  const color = getColor(value);

  // Get label based on sharpe ratio
  const getLabel = (sharpe: number): string => {
    if (sharpe >= 2) return 'Excellent';
    if (sharpe >= 1) return 'Good';
    if (sharpe >= 0) return 'Fair';
    return 'Poor';
  };

  return (
    <div className="flex flex-col items-center">
      <div className="relative w-40 h-20 overflow-hidden">
        {/* Gauge background */}
        <div className="absolute inset-0">
          <div className="w-40 h-40 rounded-full border-8 border-gray-200 dark:border-gray-700" />
        </div>
        {/* Gauge filled arc */}
        <div
          className="absolute inset-0 w-40 h-40 rounded-full border-8 border-transparent"
          style={{
            borderTopColor: color,
            borderRightColor: color,
            transform: `rotate(${-45 + normalizedValue * 1.8}deg)`,
            transformOrigin: 'center',
          }}
        />
        {/* Needle */}
        <div
          className="absolute left-1/2 bottom-0 w-1 h-16 bg-gray-900 dark:bg-gray-100 origin-bottom"
          style={{
            transform: `translateX(-50%) rotate(${rotation}deg)`,
          }}
        />
        {/* Center circle */}
        <div className="absolute left-1/2 bottom-0 w-4 h-4 bg-gray-900 dark:bg-gray-100 rounded-full transform -translate-x-1/2" />
      </div>
      
      {/* Value display */}
      <div className="mt-2 text-center">
        <span className="text-2xl font-bold" style={{ color }}>
          {value.toFixed(2)}
        </span>
        <p className="text-sm text-gray-500 dark:text-gray-400">{getLabel(value)}</p>
      </div>
    </div>
  );
}