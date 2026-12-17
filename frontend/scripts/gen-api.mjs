// 从后端导出 OpenAPI 并生成前端类型：npm run gen:api
// 后端改了接口字段后执行一次，tsc 会指出所有需要跟着改的前端代码。
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";

const here = path.dirname(fileURLToPath(import.meta.url));
const backend = path.resolve(here, "../../backend");
const out = path.resolve(here, "../openapi.json");
const python = process.env.PYTHON || (process.platform === "win32" ? "python" : "python3");

const json = execFileSync(python, ["-m", "app.dump_openapi"], { cwd: backend, encoding: "utf8" });
writeFileSync(out, json);
execFileSync("npx", ["openapi-typescript", out, "-o", "src/api/schema.d.ts"], {
  cwd: path.resolve(here, ".."),
  stdio: "inherit",
  shell: process.platform === "win32",
});
