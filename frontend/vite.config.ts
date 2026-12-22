import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    // In dev the API runs separately (uvicorn on :8000); SSE works through this proxy too.
    proxy: { "/api": "http://localhost:8000" },
  },
});
