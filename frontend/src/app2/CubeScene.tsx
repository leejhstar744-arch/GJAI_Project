import React from 'react';
import './cubeScene.css';

// 2026-11-24 큐브 시뮬레이션 그림(모바일 앱 상태 화면 · 웹 대시보드).
// 2026-11-30: 바탕을 실제 큐브 모습(/smart-cube-v3.webp, 1254×1254 — 문 · 경첩 · 6구 트레이 · 아래 칸 물통 · 펌프 · 호스)으로 바꿨다.
//   모든 겹침은 이 그림 좌표로 그린다. 카메라 · 팬 · 조명 막대 · 물통 · 펌프 · 호스는 그림에 이미 있다.
//   - 물을 줄 때(펌프 보고 켜짐) 호스 안으로 물이 흐르고, 펌프 둘레에 거품, 트레이 밑에 물이 차오른다.
//   - 조명·팬·펌프 모습은 장치가 "보고한" 상태(props)만 따른다. 누른 순간 바뀌지 않는다.
// src/components/CubeActivity.tsx 의 좌표와 그림 방식을 그대로 가져왔다.

export const IMG = { src: '/smart-cube-v3.webp', w: 1254, h: 1254 };
export const VIEW = { x: 140, y: 12, w: 980, h: 1215 }; // 큐브 부분(받침 그림자까지)
const CHAMBER = { x: 205, y: 172, w: 1050 - 205, h: 907 - 172 }; // 위 칸(재배 칸)
const LED_BAR = { x: 258, y: 188, w: 1003 - 258 };
const EXHAUST = { x: 867, y: 298 }; // 뒷벽 오른쪽 위 배기팬
const CIRCULATION = { x: 245, y: 462, sx: 0.42 }; // 왼쪽 옆벽 순환팬(비스듬히 보여 가로로 눌림)
// 그림 속 호스(아래 칸: 펌프 → 가운데 가로대, 위 칸: 가로대 → 트레이 오른쪽 아래 이음새)와 펌프 자리
const HOSES = ['M884 1068V962', 'M975 897V842Q975 826 959 825H940'];
const PUMP = { x: 865, y: 1097 };
// 화분 밑동(젖은 흙 표시 자리): 왼쪽 · 오른쪽 · 앞 가운데
const POTS = [{ x: 414, y: 700 }, { x: 839, y: 700 }, { x: 627, y: 786 }];

export interface CubeSceneState {
  live: boolean;
  led: number; // 0~100, 0이면 꺼짐
  inner: number; // 순환팬 0~3
  outer: number; // 배기팬 0~3
  pump: boolean;
}

// box: 다른 SVG 안에 넣을 때 자리(그 SVG 좌표). 없으면 부모 폭에 맞춰 늘어난다.
export const CubeScene: React.FC<{ s: CubeSceneState; label: string; box?: { x: number; y: number; w: number; h: number } }> = ({ s, label, box }) => {
  const id = React.useId().replace(/:/g, '');
  const led = s.live && s.led > 0;
  const level = led ? s.led / 100 : 0;
  const pump = s.live && s.pump;
  return (
    <svg className={`sc ${s.live ? '' : 'is-offline'} ${pump ? 'is-pumping' : ''} ${led ? 'is-lit' : 'is-dark'}`}
      viewBox={`${VIEW.x} ${VIEW.y} ${VIEW.w} ${VIEW.h}`} role="img" aria-label={label}
      {...(box ? { x: box.x, y: box.y, width: box.w, height: box.h, style: { width: box.w, height: box.h } } : {})}>
      <defs>
        <radialGradient id={`${id}-glow`} cx=".5" cy="0" r="1">
          <stop offset="0" stopColor="#ff7fb5" stopOpacity=".55" />
          <stop offset=".7" stopColor="#ffb3d2" stopOpacity=".14" />
          <stop offset="1" stopColor="#ffb3d2" stopOpacity="0" />
        </radialGradient>
        <linearGradient id={`${id}-fade`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#fff" stopOpacity="0" /><stop offset="1" stopColor="#fff" stopOpacity=".28" />
        </linearGradient>
        <linearGradient id={`${id}-water`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#9fd2ef" /><stop offset="1" stopColor="#3f8fc6" />
        </linearGradient>
        {/* 반투명 플라스틱 통: 가장자리는 진하고 가운데는 비친다 */}
        <linearGradient id={`${id}-tf`} x1="0" y1="0" x2="1" y2="0">
          <stop offset="0" stopColor="#dfe6ea" stopOpacity=".95" /><stop offset=".08" stopColor="#f7fafb" stopOpacity=".55" />
          <stop offset=".9" stopColor="#f2f6f8" stopOpacity=".45" /><stop offset="1" stopColor="#d3dce1" stopOpacity=".95" />
        </linearGradient>
        <linearGradient id={`${id}-lid`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#f4f7f8" /><stop offset="1" stopColor="#d9e0e4" />
        </linearGradient>
        <linearGradient id={`${id}-pump`} x1="0" y1="0" x2="1" y2="0">
          <stop offset="0" stopColor="#3a4248" /><stop offset=".45" stopColor="#5a646b" /><stop offset="1" stopColor="#2b3136" />
        </linearGradient>
        {/* 팬이 돌 때 날개가 번져 보이는 원 */}
        <radialGradient id={`${id}-blur`} cx=".5" cy=".5" r=".5">
          <stop offset="0" stopColor="#dfeee8" stopOpacity=".1" /><stop offset=".55" stopColor="#dfeee8" stopOpacity=".5" />
          <stop offset=".85" stopColor="#dfeee8" stopOpacity=".25" /><stop offset="1" stopColor="#dfeee8" stopOpacity="0" />
        </radialGradient>
      </defs>

      {/* 새 그림(바탕 투명): 실제 큐브 모습 */}
      <image className="sc-base" href={IMG.src} x="0" y="0" width={IMG.w} height={IMG.h} />

      {/* 물 줄 때: 그림 속 호스 안으로 물이 흐르고 펌프 둘레에 거품 */}
      {HOSES.map((d) => (
        <g key={d}>
          <path className="sc-hose-fill" d={d} fill="none" strokeWidth="9" strokeLinecap="round" />
          <path className="sc-stream" d={d} fill="none" stroke="#e3f4ff" strokeWidth="3.5" strokeDasharray="10 14" strokeLinecap="round" />
        </g>
      ))}
      <g className="sc-bubbles">
        {[[-52, -6], [-40, 10], [44, 4], [52, -12], [-58, -20]].map(([dx, dy], i) => (
          <circle key={i} cx={PUMP.x + dx} cy={PUMP.y - 30 + dy} r={i % 2 ? 3 : 4.5} fill="none" stroke="#fff" strokeWidth="1.6" style={{ animationDelay: `${i * 0.35}s` }} />
        ))}
      </g>
      <circle className="sc-pump-led" cx={PUMP.x + 30} cy={PUMP.y - 14} r="4" fill={pump ? '#7be08f' : 'transparent'} />

      {/* 트레이 밑에 차오르는 물과 젖은 화분 밑동 */}
      <rect className="sc-tray-water" x="300" y="842" width="660" height="9" rx="4.5" fill="#55a8d5" />
      <g className="sc-wet">{POTS.map((p) => <ellipse key={p.x} cx={p.x} cy={p.y} rx="42" ry="8" fill="#3c2a1e" />)}</g>

      {/* 조명: 꺼지면 안쪽을 저녁 톤으로, 켜지면 밝기만큼 분홍빛 */}
      <rect className="sc-dark" x={CHAMBER.x} y={CHAMBER.y} width={CHAMBER.w} height={CHAMBER.h} fill="#262b3a" />
      <rect className="sc-glow" x={CHAMBER.x} y={CHAMBER.y} width={CHAMBER.w} height={CHAMBER.h} fill={`url(#${id}-glow)`} style={{ opacity: led ? 0.25 + level * 0.75 : 0 }} />
      <rect className="sc-ledbar" x={LED_BAR.x} y={LED_BAR.y - 4} width={LED_BAR.w} height="10" rx="4" style={{ opacity: led ? 0.4 + level * 0.6 : 1 }} />

      {/* 팬: 원래 그림의 팬은 그대로 두고, 켜졌을 때만 날개가 번지며 도는 모습을 얹는다. 세기만큼 빨리 돈다 */}
      {[{ ...CIRCULATION, speed: s.live ? s.inner : 0, key: 'in' }, { ...EXHAUST, sx: 1, speed: s.live ? s.outer : 0, key: 'out' }].map((f) => (
        <g key={f.key} transform={`translate(${f.x} ${f.y}) scale(${f.sx} 1)`} className={`sc-fan ${f.speed > 0 ? 'is-on' : ''}`}>
          <circle r="38" fill={`url(#${id}-blur)`} className="sc-fanblur" />
          <g className="sc-rotor is-on" style={{ animationDuration: `${1.2 / Math.max(1, f.speed)}s` }}>
            <circle r="40" fill="transparent" />
            {[0, 120, 240].map((deg) => (
              <path key={deg} transform={`rotate(${deg})`} d="M0 0C6-10 18-26 30-24C34-14 22 2 0 0Z" fill="#16302a" opacity=".55" />
            ))}
            <circle r="9" fill="#1f2b27" />
          </g>
        </g>
      ))}
      {/* 배기팬 바람: 팬 둘레로 흘러나가는 옅은 바람 줄 */}
      {s.live && s.outer > 0 && (
        <g className="sc-air" transform={`translate(${EXHAUST.x} ${EXHAUST.y})`}>
          <path d="M58-26C86-40 108-36 128-22" />
          <path d="M62 2C92-4 116 2 138 16" />
          <path d="M56 28C82 36 100 50 112 66" />
        </g>
      )}
    </svg>
  );
};
