import path from "path"
import tailwindcss from "@tailwindcss/vite"
import react from "@vitejs/plugin-react"
import { defineConfig, loadEnv } from "vite"

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  if (mode === "hosted") {
    const { VITE_PUBLIC_API_ORIGIN: origin } = loadEnv(mode, process.cwd(), "VITE_")
    const url = new URL(origin)
    if (url.origin !== origin || !(url.protocol === "https:" || (url.protocol === "http:" && ["localhost", "127.0.0.1"].includes(url.hostname)))) {
      throw new Error("VITE_PUBLIC_API_ORIGIN must be an exact HTTPS origin or local HTTP origin")
    }
  }
  return {
    plugins: [react(), tailwindcss()],
    resolve: {
      alias: {
        "@": path.resolve(import.meta.dirname, "./src"),
      },
    },
    server: {
      proxy: {
        "/api": "http://127.0.0.1:8000",
        "/ws": {
          target: "ws://127.0.0.1:8000",
          ws: true,
        },
        "/openapi.json": "http://127.0.0.1:8000",
      },
    },
  }
})
