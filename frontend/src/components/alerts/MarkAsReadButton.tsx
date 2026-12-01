'use client';

interface MarkAsReadButtonProps {
  onClick: () => void;
}

export function MarkAsReadButton({ onClick }: MarkAsReadButtonProps) {
  return (
    <button
      onClick={(e) => {
        e.stopPropagation();
        onClick();
      }}
      className="p-1.5 text-gray-400 hover:text-blue-600 dark:hover:text-blue-400 transition-all duration-normal ease-out-expo"
      aria-label="Mark as read"
    >
      <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 13l4 4L19 7" />
      </svg>
    </button>
  );
}