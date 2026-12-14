import { Check as CheckIcon, X } from 'lucide-react';
import { useState } from 'react';
import { useToast } from '../hooks/toast';
import { api } from '../services/api';
import type { Clip } from '../types';
import { Button, Input, Select } from './ui';

export const REJECT_REASONS = ['Not funny / not interesting', 'Boring or too slow', 'Needs too much context', 'Bad start', 'Cuts off mid-sentence', 'Off-topic for this creator', 'Poor framing or crop', 'Caption problems', 'Other'];

export default function DecisionBar({ c, onChange, compact }: { c: Clip; onChange?: () => void; compact?: boolean }) {
  const toast = useToast();
  const [decision, setDecision] = useState(c.decision);
  const [asking, setAsking] = useState(false);
  const [reason, setReason] = useState(REJECT_REASONS[0]), [more, setMore] = useState('');
  async function send(verdict: 'approved' | 'rejected' | 'none', why = '') {
    try {
      await api(`/api/clips/${c.id}/decision`, { method: 'POST', body: { verdict, reason: why } });
      setDecision(verdict === 'none' ? null : verdict); setAsking(false); onChange?.();
      if (verdict === 'approved') toast('Approved. ClipForge will look for more like this.');
      if (verdict === 'rejected') toast('Rejected. Reason recorded for learning.');
    } catch (ex) { toast((ex as Error).message, true); }
  }
  return (
    <div className="flex flex-col gap-2">
      <div className="flex gap-2">
        <Button size="sm" className="flex-1" variant={decision === 'approved' ? 'primary' : 'default'} aria-pressed={decision === 'approved'} onClick={() => send(decision === 'approved' ? 'none' : 'approved')}><CheckIcon className="size-3.5" />{decision === 'approved' ? 'Approved' : 'Approve'}</Button>
        <Button size="sm" className="flex-1" variant={decision === 'rejected' ? 'danger' : 'default'} aria-pressed={decision === 'rejected'} onClick={() => decision === 'rejected' ? send('none') : setAsking(!asking)}><X className="size-3.5" />{decision === 'rejected' ? 'Rejected' : 'Reject'}</Button>
      </div>
      {asking && (
        <div className={compact ? 'flex flex-col gap-2' : 'flex flex-wrap gap-2'}>
          <Select value={reason} onChange={e => setReason(e.target.value)} options={REJECT_REASONS.map(r => [r, r] as [string, string])} aria-label="Why reject" className="h-8 text-[13px]" />
          <Input value={more} maxLength={120} onChange={e => setMore(e.target.value)} placeholder="More detail (optional)" className="h-8 text-[13px]" />
          <Button size="sm" variant="danger" onClick={() => send('rejected', reason + (more.trim() ? ': ' + more.trim() : ''))}>Reject clip</Button>
        </div>
      )}
    </div>
  );
}
