import { useState } from 'react';
import { StreamRow } from '../components/creators';
import Importer from '../components/Importer';
import ProjectCard from '../components/ProjectCard';
import { Card, Empty, Loading, PageHeader, Tabs } from '../components/ui';
import { useData } from '../hooks/useData';
import { api } from '../services/api';
import type { Project, Stream } from '../types';

export default function DetectedVideos() {
  const [tab, setTab] = useState<'processed' | 'detected' | 'import'>('processed');
  const projects = useData(() => api<Project[]>('/api/projects'));
  const streams = useData(() => api<Stream[]>('/api/streams'));
  return (
    <>
      <PageHeader title="Detected Videos" sub="Uploads and broadcasts found on your creators’ channels, and every video you have imported or processed. New streams are clipped automatically, once each, and the best clips go to your Review Queue." />
      <Tabs value={tab} onChange={setTab} items={[['processed', `Processed (${projects.data?.length ?? 0})`], ['detected', `Detected on platforms (${streams.data?.length ?? 0})`], ['import', 'Import a video']]} />
      {tab === 'processed' && (!projects.data ? <Loading /> : projects.data.length ? (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">{projects.data.map(p => <ProjectCard key={p.id} p={p} />)}</div>
      ) : <Empty>Nothing processed yet. New streams from your creators are clipped here automatically, or import a video.</Empty>)}
      {tab === 'detected' && (!streams.data ? <Loading /> : streams.data.length ? (
        <Card><div className="flex flex-col divide-y divide-ink-700">{streams.data.map(s => <StreamRow key={s.id} s={s} showCreator onAction={streams.reload} />)}</div></Card>
      ) : <Empty>No videos detected yet. Add creators in Creator Management and ClipForge checks their channels.</Empty>)}
      {tab === 'import' && <Importer />}
    </>
  );
}
