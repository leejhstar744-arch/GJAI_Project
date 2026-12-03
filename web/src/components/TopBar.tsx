import { useEffect, useState } from "react";

export type ThemeId = "a" | "b" | "c";
export const THEMES: { id: ThemeId; name: string }[] = [
  { id: "a", name: "A 포레스트 라이트" },
  { id: "b", name: "B 그린 사이드바" },
  { id: "c", name: "C 크림 세이지" },
];

const KEY = "calib-studio-theme";

// 고른 테마는 이 브라우저에만 기억 (저장이 막힌 브라우저에서도 화면은 그대로 동작)
export function useTheme(): [ThemeId, (t: ThemeId) => void] {
  const [theme, setTheme] = useState<ThemeId>(() => {
    try {
      const t = localStorage.getItem(KEY);
      return t === "a" || t === "b" || t === "c" ? t : "a";
    } catch {
      return "a";
    }
  });
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try {
      localStorage.setItem(KEY, theme);
    } catch {
      /* 저장 못 해도 됨 */
    }
  }, [theme]);
  return [theme, setTheme];
}

export function TopBar({ theme, onTheme }: { theme: ThemeId; onTheme: (t: ThemeId) => void }) {
  return (
    <header className="top">
      <div className="brand">
        <span className="dot" />
        <b>보정 스튜디오</b>
        <span>트레이 칸 · 카메라 · 높이</span>
      </div>
      <div className="themes" role="group" aria-label="테마">
        {THEMES.map((t) => (
          <button key={t.id} className={t.id === theme ? "on" : ""} onClick={() => onTheme(t.id)} title={t.name}>
            {t.name}
          </button>
        ))}
      </div>
    </header>
  );
}
