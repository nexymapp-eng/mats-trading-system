'use client';

import { useState } from 'react';
import { Sidebar } from '@/components/layout/Sidebar';
import { Header } from '@/components/layout/Header';
import { AgentGrid } from '@/components/agents/AgentGrid';
import { AgentLogViewer } from '@/components/agents/AgentLogViewer';
import { useAgentStatus } from '@/hooks/useAgentStatus';
import { LoadingSpinner } from '@/components/ui/LoadingSpinner';
import { EmptyState } from '@/components/ui/EmptyState';

export default function AgentsPage() {
  const { agents, getAgentLogs, isLoading, error } = useAgentStatus();
  const [selectedAgentId, setSelectedAgentId] = useState<string | null>(null);

  const selectedAgent = selectedAgentId
    ? agents.find((a) => a.agentId === selectedAgentId)
    : null;

  const selectedLogs = selectedAgent ? getAgentLogs(selectedAgent.agentName) : [];

  const handleAgentClick = (agentId: string) => {
    setSelectedAgentId(agentId);
  };

  const handleCloseLogs = () => {
    setSelectedAgentId(null);
  };

  return (
    <div className="flex min-h-screen">
      <Sidebar />
      <div className="flex-1 pl-64">
        <Header />
        <main className="p-6">
          <div className="space-y-6">
            {/* Page Header */}
            <div className="flex items-center justify-between">
              <h1 className="text-2xl font-bold text-gray-900 dark:text-gray-100">
                Agent Health
              </h1>
              <p className="text-sm text-gray-500 dark:text-gray-400">
                {agents.filter((a) => a.status === 'running').length} / {agents.length} running
              </p>
            </div>

            {/* Content */}
            {isLoading ? (
              <div className="flex items-center justify-center py-12">
                <LoadingSpinner size="lg" />
              </div>
            ) : error ? (
              <EmptyState
                title="Failed to load agents"
                description={error.message}
                icon="error"
              />
            ) : agents.length === 0 ? (
              <EmptyState
                title="No agents configured"
                description="Agent status will appear here once the backend starts."
                icon="agents"
              />
            ) : (
              <AgentGrid agents={agents} onAgentClick={handleAgentClick} />
            )}

            {/* Log Viewer */}
            {selectedAgent && (
              <div className="mt-6">
                <AgentLogViewer
                  logs={selectedLogs}
                  agentName={selectedAgent.agentName}
                  onClose={handleCloseLogs}
                />
              </div>
            )}
          </div>
        </main>
      </div>
    </div>
  );
}