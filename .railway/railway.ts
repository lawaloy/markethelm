// Railway Infrastructure as Code for hosted staging.
// Plan and apply with the Railway CLI: railway config plan / railway config apply.
// See docs/DEPLOYMENT.md, "Deploying on Railway".
import {
  defineRailway,
  github,
  postgres,
  project,
  service,
} from "railway/iac";

const source = github("lawaloy/markethelm", { branch: "main" });
const build = { builder: "DOCKERFILE", dockerfilePath: "Dockerfile.web" } as const;

// Dockerfile.web has no ENTRYPOINT, so a start command replaces its CMD. The
// /bin/sh -c wrapper ignores any arguments the image might append.
const shellStart = (command: string) => `/bin/sh -c "exec ${command}"`;

export default defineRailway(() => {
  const db = postgres("Postgres");

  // API + dashboard. The image listens on $PORT; migrations run at startup.
  const web = service("web", {
    source,
    build,
    healthcheck: "/health/ready",
    healthcheckTimeout: 300,
    deploy: { restartPolicyType: "ON_FAILURE", restartPolicyMaxRetries: 10 },
  });

  // Scheduled alert worker, same command as docker-compose.staging.yml.
  const worker = service("alert-worker", {
    source,
    build,
    start: shellStart("markethelm alerts run --loop"),
    deploy: { restartPolicyType: "ALWAYS" },
  });

  // One-shot collector run every 15 minutes (UTC). Each run collects a due
  // session or exits, and retries follow MARKET_REFRESH_RETRY_SECONDS.
  const collector = service("market-collector", {
    source,
    build,
    start: shellStart("markethelm collect-market-data"),
    deploy: { cronSchedule: "*/15 * * * *", restartPolicyType: "NEVER" },
  });

  return project("markethelm", {
    // Variables stay in the Railway dashboard; apply never reads, changes, or
    // deletes them. Link MARKETHELM_DATABASE_URL to the database there.
    variables: { managed: false },
    resources: [db, web, worker, collector],
  });
});
