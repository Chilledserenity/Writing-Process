// Starts the backend for e2e tests on port 8799 with a throw-away data root, the mock
// provider and the mock transcriber. Nothing here touches a real library or the network.
import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const repo = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..");
const py = [join(repo, ".venv", "Scripts", "python.exe"), join(repo, ".venv", "bin", "python")].find(existsSync) ?? "python";
const dataRoot = mkdtempSync(join(tmpdir(), "isre-e2e-"));
const child = spawn(py, ["-m", "backend.app.cli", "serve", "--port", "8799", "--data-root", dataRoot], {
  cwd: repo, stdio: "inherit",
  env: { ...process.env, ISRE_PROVIDER: "mock", ISRE_TRANSCRIBER: "mock", ISRE_OCR: "off", ISRE_PROVIDER_API_KEY: "" },
});
const stop = () => { child.kill(); try { rmSync(dataRoot, { recursive: true, force: true }); } catch { /* best effort */ } process.exit(0); };
process.on("SIGTERM", stop);
process.on("SIGINT", stop);
child.on("exit", (code) => process.exit(code ?? 0));
