import "dotenv/config";
import express from "express";
import { createServer } from "http";
import { publicPlatformScript } from "./publicConfig";
import { buildSecurityHeaders } from "./securityHeaders";
import { serveStatic, setupVite } from "./vite";
import { attachSignalingServer } from "../signaling";

async function startServer() {
  const app = express();
  app.disable("x-powered-by");
  const server = createServer(app);
  attachSignalingServer(server);

  const isProd = process.env.NODE_ENV !== "development";
  const securityHeaders = buildSecurityHeaders(isProd);
  app.use((_req, res, next) => {
    for (const [k, v] of Object.entries(securityHeaders)) {
      res.setHeader(k, v);
    }
    next();
  });

  // Strict small body limit (no file upload endpoints)
  app.use(express.json({ limit: "64kb" }));
  app.use(express.urlencoded({ limit: "64kb", extended: false }));

  app.get("/api/health", (_req, res) =>
    res.json({ status: "ok", mode: "zero-knowledge-signaling-relay", database: false })
  );
  app.get("/api/platform/config.js", (_req, res) => {
    res
      .set("Cache-Control", "no-store")
      .type("application/javascript")
      .send(publicPlatformScript());
  });

  // Explicitly return 404 for any removed/unknown /api/* paths (unused OAuth/tRPC surface disabled)
  app.use("/api", (_req, res) => {
    res.status(404).json({ error: "NOT_FOUND" });
  });

  // development mode uses Vite, production mode uses static files
  if (process.env.NODE_ENV === "development") {
    await setupVite(app, server);
  } else {
    serveStatic(app);
  }

  const port = Number(process.env.PORT || "3000");
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error("Invalid PORT");
  server.on("error", error => {
    console.error("Server failed:", error.message);
    process.exit(1);
  });
  server.listen(port, "0.0.0.0", () => console.log(`Server listening on port ${port}`));
}

startServer().catch(error => {
  console.error(error);
  process.exit(1);
});
