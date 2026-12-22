import { safeError } from "../utils/safe-error.js";
import "dotenv/config";
import Koa from "koa";
import Router from "@koa/router";
import { pathToFileURL } from "node:url";
import { registrationDiscovery } from "../discovery/registration.js";
import { publicationDiscovery } from "../discovery/publication/index.js";
import { resultsDiscovery } from "../discovery/results.js";
import { getLlmModel } from "../utils/llm.js";

// Limit publications sent to LLM result detection.
const LIMIT_PUBS = 15;

const ALLOWED_REASONING = [
  "none",
  "minimal",
  "low",
  "medium",
  "high",
  "xhigh",
  "max",
];

/**
 * Parse and validate optional model/reasoning query params.
 * Returns overrides object, or null if validation failed (400 already set).
 */
function parseModelOverrides(ctx) {
  const { model, reasoning } = ctx.query;
  const overrides = {};

  if (model) {
    if (model !== getLlmModel()) {
      ctx.status = 400;
      ctx.body = {
        error: `Invalid model "${model}". Configured model: ${getLlmModel()}`,
      };
      return null;
    }
    overrides.model = model;
  }

  if (reasoning) {
    if (!ALLOWED_REASONING.includes(reasoning)) {
      ctx.status = 400;
      ctx.body = {
        error: `Invalid reasoning "${reasoning}". Allowed: ${ALLOWED_REASONING.join(", ")}`,
      };
      return null;
    }
    overrides.reasoning = reasoning;
  }

  return overrides;
}

const app = new Koa();
const router = new Router();

// Same-origin clients and local CLI callers only. No cross-origin API access.
app.use(async (ctx, next) => {
  const port = ctx.req.socket.localPort;
  const host = ctx.get("host").toLowerCase();
  const allowedHosts = new Set([`127.0.0.1:${port}`, `localhost:${port}`]);
  const origin = ctx.get("origin");
  if (!allowedHosts.has(host) || (origin && origin !== `http://${host}`) ||
      ctx.get("sec-fetch-site") === "cross-site") {
    ctx.status = 403;
    return;
  }
  await next();
});
app.on("error", (error) => console.error("HTTP request failed:", safeError(error)));

// Endpoint to fetch trial data by trial ID
router.get("/api/trials/:nctId", async (ctx) => {
  try {
    const trialId = ctx.params.nctId;

    if (!trialId) {
      ctx.status = 400;
      ctx.body = { error: "Trial ID is required" };
      return;
    }

    const trial = await registrationDiscovery(trialId);

    if (trial) {
      ctx.body = trial;
    } else {
      ctx.status = 404;
      ctx.body = { error: "Trial not found" };
    }
  } catch (error) {
    ctx.status = 500;
    ctx.body = { error: "Failed to read trial data" };
  }
});

router.get("/api/publications/:nctId", async (ctx) => {
  const trialId = ctx.params.nctId;
  try {

    if (!trialId) {
      ctx.status = 400;
      ctx.body = { error: "Trial ID is required" };
      return;
    }

    const overrides = parseModelOverrides(ctx);
    if (overrides === null) return;

    // Uses default live strategies from config
    const [pubs, errors] = await publicationDiscovery(
      trialId,
      undefined,
      overrides
    );

    if (pubs) {
      const sanitizedErrors = errors.map((e) => ({
        strategy: e.fn,
        error: "Strategy failed",
      }));
      ctx.body = { pubs, errors: sanitizedErrors };
    } else {
      ctx.status = 404;
      ctx.body = { error: "Publications not found" };
    }
  } catch (error) {
    console.error("Error retrieving trial publications:", safeError(error));
    ctx.status = 500;
    ctx.body = {
      error: "Failed to retrieve publications for trial ID: " + trialId,
    };
  }
});

router.get("/api/results/:nctId/:pmid", async (ctx) => {
  const trialId = ctx.params.nctId;
  const pmid = ctx.params.pmid;
  try {
    if (!trialId) {
      ctx.status = 400;
      ctx.body = { error: "Trial ID is required" };
      return;
    }

    if (!pmid) {
      ctx.status = 400;
      ctx.body = { error: "PMID is required" };
      return;
    }

    const overrides = parseModelOverrides(ctx);
    if (overrides === null) return;

    const discoveredResults = await resultsDiscovery(trialId, pmid, overrides);

    ctx.body = discoveredResults;
  } catch (error) {
    console.error("Error searching for results publications:", safeError(error));
    ctx.status = 500;
    ctx.body = {
      error: `Failed to retrieve results for publication: ${pmid} and trial ${trialId}`,
    };
  }
});

// Use the router middleware
app.use(router.routes());
app.use(router.allowedMethods());

export function startServer(port = Number(process.env.PORT || 3001)) {
  return app.listen(port, "127.0.0.1");
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const server = startServer();
  server.on("listening", () => {
    console.log(`Server running on http://127.0.0.1:${server.address().port}`);
  });
}
