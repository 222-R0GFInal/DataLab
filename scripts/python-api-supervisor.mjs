import { existsSync } from "node:fs";
import { spawn } from "node:child_process";
import { join } from "node:path";

/**
 * The Python service is a sidecar: same repo, own port, own metadata DB.
 * It is opt-in so the TypeScript stack keeps working unchanged when it is disabled.
 */
export function pythonApiEnabled(env = process.env) {
  return /^(1|true|yes|on)$/iu.test(String(env.PY_API_ENABLED ?? "").trim());
}

export function resolvePythonApiRuntime(root, env = process.env) {
  const port = Number(env.PY_API_PORT ?? "8790");
  const host = env.PY_API_HOST ?? "127.0.0.1";
  const candidates =
    process.platform === "win32"
      ? [join(root, ".venv", "Scripts", "python.exe"), "python.exe", "python"]
      : [join(root, ".venv", "bin", "python"), "python3", "python"];
  const interpreter = candidates.find((candidate) => candidate.includes("python") && (!candidate.includes(".venv") || existsSync(candidate)));
  const serviceDir = join(root, "services", "api-python");
  return {
    host,
    port,
    interpreter: interpreter ?? (process.platform === "win32" ? "python" : "python3"),
    serviceDir,
    healthUrl: `http://${host}:${port}/health`,
  };
}

export function spawnPythonApi({ root, runtime, env = process.env }) {
  const child = spawn(
    runtime.interpreter,
    ["-m", "uvicorn", "app.main:app", "--host", runtime.host, "--port", String(runtime.port)],
    {
      cwd: runtime.serviceDir,
      env: { ...env, PY_API_PORT: String(runtime.port), PY_API_HOST: runtime.host },
      stdio: "inherit",
      shell: process.platform === "win32",
    },
  );
  child.on("error", (error) => console.error(`[stack] Unable to start Python API: ${error.message}`));
  return { child, label: "Python API" };
}

export async function waitForPythonApi(runtime, timeoutMs = 30_000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(runtime.healthUrl, { signal: AbortSignal.timeout(1_500) });
      if (response.ok) return true;
    } catch {
      // not ready yet
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  return false;
}
