import path from "path"
import tailwindcss from "@tailwindcss/vite"
import react from "@vitejs/plugin-react"
import { defineConfig, loadEnv } from "vite"

// https://vite.dev/config/
export default defineConfig(({ command, mode }) => {
  const isolated = process.env.ARYA_VITE_NO_DOTENV === "1"
  const env = command === "serve" && !isolated
    ? loadEnv(mode, path.resolve(import.meta.dirname, ".."), "MESH_AGENT_TOKEN")
    : {}
  const meshToken = process.env.MESH_AGENT_TOKEN || env.MESH_AGENT_TOKEN
  const meshAgentHeaders = meshToken
    ? { "X-Mesh-Agent-Token": meshToken }
    : {}

  return {
    envDir: isolated || command === "build" ? false : undefined,
    plugins: [react(), tailwindcss()],
    resolve: {
      alias: {
        "@": path.resolve(import.meta.dirname, "./src"),
      },
    },
    server: {
      allowedHosts: ["209a-202-131-121-45.ngrok-free.app"],
      proxy: {
        "/api": {
          target: "http://127.0.0.1:8000",
          headers: meshAgentHeaders,
        },
        "/ws": {
          target: "ws://127.0.0.1:8000",
          ws: true,
          headers: meshAgentHeaders,
        },
        "/openapi.json": {
          target: "http://127.0.0.1:8000",
          headers: meshAgentHeaders,
        },
      },
    },
  }
})