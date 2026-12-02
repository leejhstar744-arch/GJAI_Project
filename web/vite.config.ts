import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// 개발 중: 화면은 5173, /api 요청은 FastAPI(8000)로 전달.
// 빌드(npm run build) 결과 dist/ 는 FastAPI 가 그대로 내보냄.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: { "/api": "http://127.0.0.1:8000" },
  },
});
