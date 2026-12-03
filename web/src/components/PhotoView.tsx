import { useState } from "react";
import { api } from "../api";

// 3단계: 사진만. 구멍 원 · 끌기는 4단계에서 이 위에 SVG 로 올림.
export function PhotoView({ photoId, cam, width, caption }: { photoId: string | null; cam: string; width: number; caption?: string }) {
  const [failed, setFailed] = useState<string | null>(null);
  if (!photoId) return <div className="photo"><div className="empty">사진을 고르세요</div></div>;
  const url = api.photoUrl(photoId, cam, width);
  return (
    <>
      <div className="photo">
        {failed === url ? (
          <div className="empty">사진을 불러오지 못했습니다</div>
        ) : (
          <img key={url} src={url} alt={`${cam} 카메라 사진`} onError={() => setFailed(url)} />
        )}
      </div>
      {caption && <p className="cap">{caption}</p>}
    </>
  );
}
