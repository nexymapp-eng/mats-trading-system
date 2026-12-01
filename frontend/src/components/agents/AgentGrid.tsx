'use client';

import type { AgentStatus } from '@/types';
import { AgentCard } from './AgentCard';

interface AgentGridProps {
  agents: AgentStatus[];
  onAgentClick?: (agentId: string) => void;
}

export function AgentGrid({ agents, onAgentClick }: AgentGridProps) {
  if (!agents || agents.length === 0) {
    return (
      <div className="text-center py-12 text-gray-500 dark:text-gray-400">
        No agents found
      </div>
    );
  }

  return (
    <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
      {(agents ?? []).map((agent) => (
        <AgentCard
          key={agent.agentId}
          agent={agent}
          onViewLogs={onAgentClick ? () => onAgentClick(agent.agentId) : undefined}
        />
      ))}
    </div>
  );
}