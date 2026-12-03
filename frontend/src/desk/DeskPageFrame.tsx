import React from 'react';
import { Link } from 'react-router-dom';
import { Bell, Camera, Wrench, Grid3x3, Image, NotebookText, FileText, FlaskConical, Leaf, LogOut, Plug, RefreshCw, Router, SlidersHorizontal, Sprout } from 'lucide-react';
import type { AppMenuItem } from '../lib/appMenu';
import type { TabId } from '../lib/routes';
import './desk.css';

// 기능 페이지(장치 연결 · 알림 이력 · 프리셋 · 개발자용) 틀 (2026-11-29 사용자 결정: 옛 디자인을 빼고 웹 대시보드와 같은 틀로).
// 위쪽 줄과 왼쪽 아이콘은 대시보드(DeskDashboard)와 같은 모양 · 같은 class 를 쓴다. 안쪽 옛 화면은 .dk-page 아래 CSS 로 새 디자인에 맞춘다.
const ICON: Partial<Record<TabId, React.ElementType>> = {
  devices: Plug,
  logs: Bell,
  actuators: SlidersHorizontal,
  reports: FileText,
  'notification-lab': Camera,
  camera: Image,
  growth: NotebookText,
  cells: Grid3x3,
  'notify-lab': FlaskConical,
  edge: Router, // 2026-12-02 젯슨 엣지 서버
};

export interface DeskPageFrameProps {
  activeTab: TabId;
  homeHref: string;
  menu: AppMenuItem[];
  alertsCount: number;
  userEmail: string | null;
  instanceLabel: string | null;
  status: { state: 'connecting' | 'ok' | 'error'; text: string; detail?: string };
  onRefresh: () => void;
  canStop: boolean;
  onEmergencyStop: () => void;
  devMode: boolean;
  onToggleDev: () => void;
  canSignOut: boolean;
  onSignOut: () => void;
  banner?: React.ReactNode;
  children: React.ReactNode;
}

export const DeskPageFrame: React.FC<DeskPageFrameProps> = (p) => {
  const current = p.menu.find((x) => x.key === p.activeTab);
  const logsHref = p.menu.find((x) => x.key === 'logs')?.to;
  return (
    <div className="dk-root">
      <div className="dk-panel">
        <header className="dk-top">
          <Link className="dk-logo" to={p.homeHref} aria-label="내 큐브로"><Sprout aria-hidden="true" /></Link>
          <nav className="dk-tabs" aria-label="화면">
            <Link to={p.homeHref} className="dk-tab-link">내 큐브</Link>
            {current && <span className="dk-tab-link is-on" aria-current="page"><span className="dk-tab-dot" aria-hidden="true" />{current.label}</span>}
          </nav>
          {p.instanceLabel && <span className="dk-page-inst" title="지금 보는 큐브 묶음">{p.instanceLabel}</span>}
          <div className="dk-top-right">
            <span className={`dk-conn is-${p.status.state}`} role="status" title={p.status.detail}>
              <i aria-hidden="true" />{p.status.text}
            </span>
            <button type="button" className="dk-circle" onClick={p.onRefresh} aria-label="큐브 목록 다시 불러오기"><RefreshCw aria-hidden="true" /></button>
            {logsHref && (
              <Link className={`dk-circle ${p.activeTab === 'logs' ? 'is-on' : ''}`} to={logsHref} aria-current={p.activeTab === 'logs' ? 'page' : undefined} aria-label={`알림 이력${p.alertsCount ? `, 확인할 알림 ${p.alertsCount}건` : ''}`}>
                <Bell aria-hidden="true" />{p.alertsCount > 0 && <span className="dk-badge">{p.alertsCount}</span>}
              </Link>
            )}
            {p.canStop && <button type="button" className="dk-stop" onClick={p.onEmergencyStop}>긴급 정지</button>}
          </div>
        </header>
        {p.banner}
        <div className="dk-body">
          {/* 2026-11-30: 메인과 같이 마우스를 올리면 이름이 펼쳐진다 */}
          <nav className="dk-rail dk-rail-x" aria-label="주 메뉴">
            <div className="dk-rail-in">
            <Link className="dk-rail-btn" to={p.homeHref}><Leaf aria-hidden="true" /><span>내 큐브</span></Link>
            {/* 알림 이력은 오른쪽 위 종 아이콘에 있으므로 왼쪽 줄에서는 뺀다(2026-11-30 중복 정리) */}
            {p.menu.filter((x) => x.key !== 'logs').map((x) => {
              const Icon = ICON[x.key] ?? SlidersHorizontal;
              const on = x.key === p.activeTab;
              return (
                <Link key={x.key} className={`dk-rail-btn ${on ? 'is-on' : ''}`} to={x.to} aria-current={on ? 'page' : undefined} title={x.label}>
                  <Icon aria-hidden="true" /><span>{x.label}</span>
                </Link>
              );
            })}
            <button type="button" className={`dk-rail-btn dk-rail-dev ${p.devMode ? 'is-on' : ''}`} aria-pressed={p.devMode} onClick={p.onToggleDev} title={`개발자 도구 ${p.devMode ? '켜짐' : '꺼짐'}`}>
              <Wrench aria-hidden="true" /><span>개발자 도구</span>
            </button>
            {p.canSignOut && <button type="button" className="dk-rail-btn dk-rail-out" onClick={p.onSignOut} aria-label="로그아웃"><LogOut aria-hidden="true" /><span>로그아웃</span></button>}
            </div>
          </nav>
          <main className="dk-page">{p.children}</main>
        </div>
      </div>
    </div>
  );
};
