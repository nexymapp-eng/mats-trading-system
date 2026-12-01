'use client';

import { useState, useEffect, useCallback } from 'react';
import { useSupabase } from '@/lib/supabase/context';
import type { ConnectionStatus } from '@/types';
import type { RealtimeChannel } from '@supabase/supabase-js';

export function useConnectionStatus() {
  const supabase = useSupabase();
  const [status, setStatus] = useState<ConnectionStatus>('connected');

  useEffect(() => {
    let channel: RealtimeChannel | undefined;
    
    try {
      channel = supabase.channel('connection-monitor');

      const handleSubscribe = (state: string) => {
        if (state === 'SUBSCRIBED') {
          setStatus('connected');
        } else if (state === 'CHANNEL_ERROR' || state === 'TIMED_OUT') {
          setStatus('disconnected');
        } else if (state === 'CLOSED') {
          setStatus('disconnected');
        }
      };

      channel.subscribe(handleSubscribe);
    } catch (err) {
      console.error('Connection monitor error:', err);
    }

    // Monitor connection health
    const interval = setInterval(() => {
      const client = supabase.realtime;
      if (client.isConnected()) {
        setStatus('connected');
      } else {
        setStatus('reconnecting');
      }
    }, 5000);

    return () => {
      if (channel) {
        supabase.removeChannel(channel);
      }
      clearInterval(interval);
    };
  }, [supabase]);

  const reconnect = useCallback(() => {
    setStatus('reconnecting');
    // Force reconnection by creating a new channel
    try {
      const testChannel = supabase.channel('reconnect-test');
      testChannel.subscribe();
      setTimeout(() => supabase.removeChannel(testChannel), 1000);
    } catch (err) {
      console.error('Reconnection test error:', err);
    }
  }, [supabase]);

  return {
    status,
    isConnected: status === 'connected',
    isReconnecting: status === 'reconnecting',
    isDisconnected: status === 'disconnected',
    reconnect,
  };
}