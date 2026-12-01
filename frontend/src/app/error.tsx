'use client';

import { useEffect } from 'react';

export default function Error({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    console.error('Dashboard error:', error);
  }, [error]);

  return (
    <div className="flex flex-col items-center justify-center min-h-screen p-4">
      <h2 className="text-red-500 text-xl font-bold mb-2">Something went wrong</h2>
      <p className="text-gray-500 mb-4">{error?.message ?? 'Unknown error'}</p>
      <pre className="text-xs bg-gray-100 dark:bg-gray-800 p-4 rounded max-w-2xl overflow-auto w-full text-left">
        {error?.stack}
      </pre>
      <button
        onClick={reset}
        className="mt-4 px-4 py-2 bg-blue-500 text-white rounded hover:bg-blue-600 transition-colors"
      >
        Try Again
      </button>
    </div>
  );
}
