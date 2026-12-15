import { useCallback, useEffect, useState } from 'react';
import { HashRouter, Navigate, Route, Routes } from 'react-router-dom';
import { Loading } from './components/ui';
import { LiveProvider } from './hooks/live';
import { ToastProvider } from './hooks/toast';
import Shell from './layouts/Shell';
import Analytics from './pages/Analytics';
import Auth from './pages/Auth';
import Campaigns from './pages/Campaigns';
import ClipProfiles from './pages/ClipProfiles';
import ClipEditor, { EditorPicker } from './pages/ClipEditor';
import CreatorManagement from './pages/CreatorManagement';
import DetectedVideos from './pages/DetectedVideos';
import Intelligence from './pages/Intelligence';
import LiveCreators from './pages/LiveCreators';
import Opportunities from './pages/Opportunities';
import OverviewPage from './pages/Overview';
import ProjectPage from './pages/Project';
import Publishing from './pages/Publishing';
import PostByHand from './pages/PostByHand';
import Review from './pages/Review';
import SettingsPage from './pages/Settings';
import { api, setUnauthorizedHandler } from './services/api';
import type { Me } from './types';

export default function App() {
  const [me, setMe] = useState<Me | null>(null);
  const load = useCallback(() => api<Me>('/api/me').then(setMe).catch(() => setMe({ user: null, first_run: false, version: 0 })), []);
  useEffect(() => { load(); setUnauthorizedHandler(() => setMe(m => (m ? { ...m, user: null } : m))); }, [load]);
  if (!me) return <Loading label="Starting ClipForge…" />;
  return (
    <ToastProvider>
      {!me.user ? <Auth first={me.first_run} onDone={load} /> : (
        <LiveProvider>
          <HashRouter>
            <Shell username={me.user.username} onLogout={async () => { await api('/api/logout', { method: 'POST' }); load(); }}>
              <Routes>
                <Route path="/" element={<OverviewPage />} />
                <Route path="/live" element={<LiveCreators />} />
                <Route path="/creators" element={<CreatorManagement />} />
                <Route path="/videos" element={<DetectedVideos />} />
                <Route path="/p/:id" element={<ProjectPage />} />
                <Route path="/opportunities" element={<Opportunities />} />
                <Route path="/library" element={<Navigate to="/opportunities" replace />} />
                <Route path="/editor" element={<EditorPicker />} />
                <Route path="/clip/:id" element={<ClipEditor />} />
                <Route path="/review" element={<Review />} />
                <Route path="/campaigns" element={<Campaigns />} />
                <Route path="/profiles" element={<ClipProfiles />} />
                <Route path="/intelligence" element={<Intelligence />} />
                <Route path="/analytics" element={<Analytics />} />
                <Route path="/connections" element={<Publishing />} />
                <Route path="/handpost" element={<PostByHand />} />
                <Route path="/settings" element={<SettingsPage />} />
                <Route path="*" element={<Navigate to="/" replace />} />
              </Routes>
            </Shell>
          </HashRouter>
        </LiveProvider>
      )}
    </ToastProvider>
  );
}
